"""G1 SSE streaming chat, JSON chat, and per-user session history endpoints for Twiggy Genie."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import os
import re
import time
import uuid
import wave
from datetime import datetime
from typing import Any, AsyncGenerator, Literal, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from auth import AuthUser, get_current_user
from database import (
    AsyncSessionLocal,
    GenieChatMessage,
    GenieChatSession,
    get_genie_db,
    utcnow,
)
from genie_graph import GenieTurnResult, run_genie_turn
from memory import compact_chat_history

logger = logging.getLogger("twiggy.genie.chat")

router = APIRouter(prefix="/api/genie", tags=["Genie Chat"])


MAX_VOICE_AUDIO_BYTES = 5 * 1024 * 1024  # 5 MB
_SUPPORTED_AUDIO_MIMES: frozenset[str] = frozenset(
    {
        "audio/webm",
        "audio/wav",
        "audio/x-wav",
        "audio/mpeg",
        "audio/mp3",
        "audio/ogg",
        "audio/mp4",
        "audio/m4a",
        "audio/aac",
    }
)
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_MD_CODE_BLOCK_RE = re.compile(r"```.*?```", re.DOTALL)
_MD_INLINE_RE = re.compile(r"[`*_~]+")
_MD_HEADING_BULLET_RE = re.compile(r"(?m)^\s*(?:#{1,6}\s+|[-*•+]\s+|\d+\.\s+)")
_RUPEE_AMOUNT_RE = re.compile(r"₹\s*([0-9][0-9,]*(?:\.[0-9]+)?)")
_WHITESPACE_COLLAPSE_RE = re.compile(r"\s+")
# Comprehensive Unicode emoji, pictograph, flag, skin-tone, ZWJ, and variation-selector stripper.
_EMOJI_RE = re.compile(
    "["
    "\U0001F1E0-\U0001F1FF"  # flags
    "\U0001F300-\U0001F5FF"  # misc symbols & pictographs
    "\U0001F600-\U0001F64F"  # emoticons
    "\U0001F680-\U0001F6FF"  # transport & map
    "\U0001F700-\U0001F77F"  # alchemical
    "\U0001F780-\U0001F7FF"  # geometric extended
    "\U0001F800-\U0001F8FF"  # supplemental arrows-C
    "\U0001F900-\U0001F9FF"  # supplemental symbols & pictographs
    "\U0001FA00-\U0001FA6F"  # chess & extended-A
    "\U0001FA70-\U0001FAFF"  # symbols & pictographs extended-B
    "\U00002600-\U000026FF"  # misc symbols (stars, checks, food, weather)
    "\U00002700-\U000027BF"  # dingbats (sparkles, checkmarks, hearts)
    "\U00002300-\U000023FF"  # misc technical (clocks, timers)
    "\U00002B00-\U00002BFF"  # arrows & geometric shapes
    "\U0000FE0E\U0000FE0F"   # text/emoji variation selectors
    "\U0000200D"             # ZWJ
    "\U000020E3"             # combining enclosing keycap
    "]+",
    flags=re.UNICODE,
)


def format_spoken_reply(markdown: str) -> str:
    """Strip markdown, emojis, and symbols; convert INR amounts into natural TTS-friendly speech."""
    if not markdown:
        return ""
    text = _MD_CODE_BLOCK_RE.sub(" ", markdown)
    text = _MD_LINK_RE.sub(r"\1", text)
    text = _MD_HEADING_BULLET_RE.sub("", text)
    text = _MD_INLINE_RE.sub("", text)
    text = _RUPEE_AMOUNT_RE.sub(lambda m: f"{m.group(1).replace(',', '')} rupees", text)
    text = _EMOJI_RE.sub(" ", text)
    text = text.replace("|", ", ")
    text = _WHITESPACE_COLLAPSE_RE.sub(" ", text).strip()
    return text


class GenieChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    session_id: Optional[str] = None
    input_mode: Literal["text", "voice"] = "text"
    locale: Literal["en-IN", "hi-IN"] = "en-IN"

    @field_validator("message")
    @classmethod
    def _validate_message_not_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Message cannot be empty or whitespace only.")
        return cleaned


class GenieChatResponse(BaseModel):
    session_id: str
    reply: str
    spoken_reply: Optional[str] = None
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    cart: Optional[dict[str, Any]] = None
    preview: Optional[dict[str, Any]] = None
    order: Optional[dict[str, Any]] = None
    history_cards: list[dict[str, Any]] = Field(default_factory=list)
    pending_confirmation_id: Optional[str] = None
    pending_high_value: bool = False
    high_value_prompted: bool = False
    token_usage: dict[str, int] = Field(default_factory=dict)
    latency_ms: float = 0.0


class VoiceTranscribeResponse(BaseModel):
    transcript: str
    locale: Literal["en-IN", "hi-IN"]
    provider: str


class GenieSessionSummary(BaseModel):
    id: str
    title: str
    pending_confirmation_id: Optional[str] = None
    pending_high_value: bool = False
    created_at: datetime
    updated_at: datetime


class GenieMessageItem(BaseModel):
    id: int
    role: str
    content: str
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    meta: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


def _build_session_title(initial_message: str) -> str:
    collapsed = " ".join(initial_message.split())
    return collapsed[:80] if collapsed else "New Order Chat"


def _build_assistant_meta(result: GenieTurnResult) -> dict[str, Any]:
    meta: dict[str, Any] = {
        "token_usage": result.token_usage,
        "latency_ms": result.latency_ms,
        "pending_confirmation_id": result.pending_confirmation_id,
        "pending_high_value": bool(result.pending_high_value),
        "high_value_prompted": bool(result.high_value_prompted),
    }
    if result.cart is not None:
        meta["cart"] = result.cart
    if result.preview is not None:
        meta["preview"] = result.preview
    if result.order is not None:
        meta["order"] = result.order
    if result.history_cards:
        meta["history_cards"] = result.history_cards
    return meta


def _format_sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


async def _get_or_create_session(
    db: AsyncSession,
    user: AuthUser,
    session_id: Optional[str],
    initial_message: str,
) -> GenieChatSession:
    """Load an existing session strictly owned by `user`, or create a fresh UUID session."""
    cleaned_sid = session_id.strip() if isinstance(session_id, str) else ""
    if cleaned_sid:
        session = (
            await db.execute(
                select(GenieChatSession).where(
                    GenieChatSession.id == cleaned_sid,
                    GenieChatSession.user_id == user.user_id,
                )
            )
        ).scalar_one_or_none()
        if session is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Session '{cleaned_sid}' not found.",
            )
        return session

    now = utcnow()
    session = GenieChatSession(
        id=str(uuid.uuid4()),
        user_id=user.user_id,
        title=_build_session_title(initial_message),
        created_at=now,
        updated_at=now,
    )
    db.add(session)
    await db.flush()
    return session


async def _load_recent_history(
    db: AsyncSession,
    session_or_id: Any,
    limit: int = 40,
) -> list[dict[str, str]]:
    """Load and deterministically compact user/assistant history for bounded token usage."""
    session_id = session_or_id.id if hasattr(session_or_id, "id") else str(session_or_id)
    rows = list(
        (
            await db.execute(
                select(GenieChatMessage)
                .where(
                    GenieChatMessage.session_id == session_id,
                    GenieChatMessage.role.in_(("user", "assistant")),
                )
                .order_by(GenieChatMessage.id.asc())
            )
        )
        .scalars()
        .all()
    )
    if len(rows) > limit:
        rows = rows[-limit:]

    existing_summary = getattr(session_or_id, "context_summary", "") or ""
    upto_id = int(getattr(session_or_id, "summary_upto_message_id", 0) or 0)
    recent_history, updated_summary, new_upto = compact_chat_history(
        rows,
        existing_summary=existing_summary,
        summary_upto_id=upto_id,
        keep_recent=6,
    )
    if hasattr(session_or_id, "context_summary") and (
        updated_summary != existing_summary or new_upto != upto_id
    ):
        session_or_id.context_summary = updated_summary
        session_or_id.summary_upto_message_id = new_upto

    if updated_summary:
        return [
            {"role": "assistant", "content": f"[Earlier summary] {updated_summary}"},
            *recent_history,
        ]
    return recent_history


async def _persist_turn_outcome(
    db: AsyncSession,
    session_id: str,
    user_id: str,
    result: GenieTurnResult,
) -> None:
    """Update confirmation-gate state on the session and persist the assistant message."""
    session = (
        await db.execute(
            select(GenieChatSession).where(
                GenieChatSession.id == session_id,
                GenieChatSession.user_id == user_id,
            )
        )
    ).scalar_one_or_none()
    if session is None:
        return

    now = utcnow()
    session.pending_confirmation_id = result.pending_confirmation_id
    session.pending_total_amount = result.pending_total_amount
    session.pending_high_value = bool(result.pending_high_value)
    session.high_value_prompted = bool(result.high_value_prompted)
    session.updated_at = now

    assistant_msg = GenieChatMessage(
        session_id=session_id,
        role="assistant",
        content=result.reply,
        tool_calls=list(result.tool_calls or []),
        meta=_build_assistant_meta(result),
        created_at=now,
    )
    db.add(assistant_msg)
    await db.commit()


@router.post("/chat", response_model=GenieChatResponse)
async def genie_chat(
    req: GenieChatRequest,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_genie_db),
) -> GenieChatResponse:
    """Run a single conversational Genie turn and return the complete structured JSON response."""
    session = await _get_or_create_session(db, user, req.session_id, req.message)
    history = await _load_recent_history(db, session)

    now = utcnow()
    session.updated_at = now
    db.add(
        GenieChatMessage(
            session_id=session.id,
            role="user",
            content=req.message,
            tool_calls=[],
            meta={},
            created_at=now,
        )
    )
    await db.commit()

    session_id = session.id
    pending_confirmation_id = session.pending_confirmation_id
    pending_total_amount = session.pending_total_amount
    pending_high_value = bool(session.pending_high_value)
    high_value_prompted = bool(session.high_value_prompted)

    result = await run_genie_turn(
        user=user,
        session_id=session_id,
        message=req.message,
        history=history,
        pending_confirmation_id=pending_confirmation_id,
        pending_total_amount=pending_total_amount,
        pending_high_value=pending_high_value,
        high_value_prompted=high_value_prompted,
    )

    await _persist_turn_outcome(db, session_id, user.user_id, result)

    return GenieChatResponse(
        session_id=session_id,
        reply=result.reply,
        spoken_reply=format_spoken_reply(result.reply),
        tool_calls=result.tool_calls,
        cart=result.cart,
        preview=result.preview,
        order=result.order,
        history_cards=result.history_cards,
        pending_confirmation_id=result.pending_confirmation_id,
        pending_high_value=bool(result.pending_high_value),
        high_value_prompted=bool(result.high_value_prompted),
        token_usage=result.token_usage,
        latency_ms=result.latency_ms,
    )


@router.post("/stream")
async def genie_stream(
    req: GenieChatRequest,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_genie_db),
) -> StreamingResponse:
    """Stream live Genie tool calls, cart/order updates, and tokens over SSE."""
    session = await _get_or_create_session(db, user, req.session_id, req.message)
    history = await _load_recent_history(db, session)

    now = utcnow()
    session.updated_at = now
    db.add(
        GenieChatMessage(
            session_id=session.id,
            role="user",
            content=req.message,
            tool_calls=[],
            meta={},
            created_at=now,
        )
    )
    await db.commit()

    session_id = session.id
    session_title = session.title
    pending_confirmation_id = session.pending_confirmation_id
    pending_total_amount = session.pending_total_amount
    pending_high_value = bool(session.pending_high_value)
    high_value_prompted = bool(session.high_value_prompted)

    async def event_stream() -> AsyncGenerator[str, None]:
        queue: asyncio.Queue[Optional[tuple[str, dict[str, Any]]]] = asyncio.Queue()
        emitted_token = False

        async def on_event(event_name: str, payload: dict[str, Any]) -> None:
            nonlocal emitted_token
            if event_name == "token":
                emitted_token = True
            await queue.put((event_name, payload))

        yield _format_sse(
            "session",
            {
                "session_id": session_id,
                "title": session_title,
            },
        )

        async def _execute_turn() -> None:
            try:
                result = await run_genie_turn(
                    user=user,
                    session_id=session_id,
                    message=req.message,
                    history=history,
                    pending_confirmation_id=pending_confirmation_id,
                    pending_total_amount=pending_total_amount,
                    pending_high_value=pending_high_value,
                    high_value_prompted=high_value_prompted,
                    on_event=on_event,
                )

                if not emitted_token and result.reply:
                    await queue.put(("token", {"delta": result.reply}))

                async with AsyncSessionLocal() as stream_db:
                    await _persist_turn_outcome(stream_db, session_id, user.user_id, result)

                await queue.put(
                    (
                        "done",
                        {
                            "session_id": session_id,
                            "reply": result.reply,
                            "spoken_reply": format_spoken_reply(result.reply),
                            "tool_calls": result.tool_calls,
                            "cart": result.cart,
                            "preview": result.preview,
                            "order": result.order,
                            "history_cards": result.history_cards,
                            "pending_confirmation_id": result.pending_confirmation_id,
                            "pending_high_value": bool(result.pending_high_value),
                            "high_value_prompted": bool(result.high_value_prompted),
                            "token_usage": result.token_usage,
                            "latency_ms": result.latency_ms,
                        },
                    )
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("Genie SSE turn failed for session %s", session_id)
                await queue.put(("error", {"message": str(exc) or "Genie turn failed."}))
            finally:
                await queue.put(None)

        worker = asyncio.create_task(_execute_turn(), name=f"genie-sse-{session_id}")
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                event_name, payload = item
                yield _format_sse(event_name, payload)
        finally:
            if not worker.done():
                worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/sessions", response_model=list[GenieSessionSummary])
async def list_sessions(
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_genie_db),
) -> list[GenieSessionSummary]:
    """List the authenticated user's Genie chat sessions sorted newest first."""
    sessions = list(
        (
            await db.execute(
                select(GenieChatSession)
                .where(GenieChatSession.user_id == user.user_id)
                .order_by(GenieChatSession.updated_at.desc(), GenieChatSession.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return [
        GenieSessionSummary(
            id=s.id,
            title=s.title,
            pending_confirmation_id=s.pending_confirmation_id,
            pending_high_value=bool(s.pending_high_value),
            created_at=s.created_at,
            updated_at=s.updated_at,
        )
        for s in sessions
    ]


@router.get("/sessions/{session_id}/messages", response_model=list[GenieMessageItem])
async def get_session_messages(
    session_id: str,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_genie_db),
) -> list[GenieMessageItem]:
    """Return all messages (including persisted order_event cards) for an owned session."""
    session = (
        await db.execute(
            select(GenieChatSession).where(
                GenieChatSession.id == session_id,
                GenieChatSession.user_id == user.user_id,
            )
        )
    ).scalar_one_or_none()
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session '{session_id}' not found.",
        )

    messages = list(
        (
            await db.execute(
                select(GenieChatMessage)
                .where(GenieChatMessage.session_id == session.id)
                .order_by(GenieChatMessage.id.asc())
            )
        )
        .scalars()
        .all()
    )
    return [
        GenieMessageItem(
            id=m.id,
            role=m.role,
            content=m.content,
            tool_calls=list(m.tool_calls or []),
            meta=dict(m.meta or {}),
            created_at=m.created_at,
        )
        for m in messages
    ]


@router.delete("/sessions/{session_id}")
async def delete_session(
    session_id: str,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_genie_db),
) -> dict[str, Any]:
    """Delete a persisted Genie chat session strictly owned by the authenticated user."""
    session = (
        await db.execute(
            select(GenieChatSession).where(
                GenieChatSession.id == session_id,
                GenieChatSession.user_id == user.user_id,
            )
        )
    ).scalar_one_or_none()
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session '{session_id}' not found.",
        )
    await db.delete(session)
    await db.commit()
    return {"ok": True, "deleted_session_id": session_id}


@router.post("/voice-transcribe", response_model=VoiceTranscribeResponse)
async def voice_transcribe(
    audio: UploadFile = File(...),
    locale: str = Form(default="en-IN"),
    _user: AuthUser = Depends(get_current_user),
) -> VoiceTranscribeResponse:
    """Transcribe short voice audio (<=5 MB) via Gemini 2.5 Pro native audio multimodal (en-IN default)."""
    norm_locale: Literal["en-IN", "hi-IN"] = "hi-IN" if locale.strip() == "hi-IN" else "en-IN"
    raw_content_type = (audio.content_type or "audio/webm").split(";", 1)[0].strip().lower()
    mime_type = raw_content_type if raw_content_type in _SUPPORTED_AUDIO_MIMES else "audio/webm"

    audio_bytes = await audio.read(MAX_VOICE_AUDIO_BYTES + 1)
    if not audio_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded audio file is empty.",
        )
    if len(audio_bytes) > MAX_VOICE_AUDIO_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="Audio file exceeds the 5 MB limit.",
        )

    api_key = (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip()
    if not api_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Voice transcription service is not configured (missing Gemini API key).",
        )

    lang_hint = (
        "Hindi or Hinglish (written in natural Roman or Devanagari script)"
        if norm_locale == "hi-IN"
        else "Indian English or Hinglish"
    )
    prompt = (
        f"Transcribe this food-ordering voice command spoken in {lang_hint}. "
        "Return ONLY the clean verbatim transcript with no extra commentary or quotes."
    )

    stt_model = DEFAULT_STT_MODEL
    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})
        response = await asyncio.to_thread(
            client.models.generate_content,
            model=stt_model,
            contents=[
                types.Part.from_bytes(data=audio_bytes, mime_type=mime_type),
                prompt,
            ],
        )
        transcript = (getattr(response, "text", None) or "").strip()
    except Exception as exc:
        logger.exception("Gemini voice transcription failed (model=%s)", stt_model)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Voice transcription failed.",
        ) from exc

    return VoiceTranscribeResponse(
        transcript=transcript,
        locale=norm_locale,
        provider=stt_model,
    )


# ---------------------------------------------------------------------------
# Voice Lab: Google Gemini TTS & STT Model Comparators (/voice) + Prod /tts
# ---------------------------------------------------------------------------

USD_TO_INR = 85.0
DEFAULT_TTS_MODEL = os.getenv("GENIE_TTS_MODEL", "gemini-3.8-flash-lite-tts").strip() or "gemini-3.8-flash-lite-tts"
DEFAULT_TTS_VOICE = os.getenv("GENIE_TTS_VOICE", "Kore").strip() or "Kore"
DEFAULT_TTS_STYLE = os.getenv(
    "GENIE_TTS_STYLE",
    "warm, friendly, brisk conversational pace, about 1.15x speed, crisp and concise with short pauses",
).strip()
DEFAULT_STT_MODEL = os.getenv("GENIE_STT_MODEL", "gemini-2.5-pro").strip() or "gemini-2.5-pro"

TTS_PREBUILT_VOICES: tuple[str, ...] = (
    "Kore",
    "Puck",
    "Aoede",
    "Charon",
    "Fenrir",
    "Zephyr",
    "Leda",
    "Orus",
)

TtsModelId = Literal[
    "gemini-3.8-flash-lite-tts",
    "gemini-3.8-flash-tts",
    "gemini-2.5-flash-preview-tts",
    "gemini-3.1-flash-tts-preview",
    "gemini-2.5-pro-preview-tts",
]

TtsVoiceName = Literal[
    "Kore",
    "Puck",
    "Aoede",
    "Charon",
    "Fenrir",
    "Zephyr",
    "Leda",
    "Orus",
]

_TTS_MODEL_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "id": "gemini-3.8-flash-lite-tts",
        "label": "Gemini 3.8 Flash-Lite TTS",
        "tier": "Lowest Cost",
        "note": "Newest lightweight Gemini TTS (native WAV). Intro pricing through Dec 31, 2026.",
        "input_per_1m_usd": 0.50,
        "output_per_1m_usd": 6.00,
        "post_2026_input_per_1m_usd": 1.00,
        "post_2026_output_per_1m_usd": 12.00,
        "deprecated_path": False,
    },
    {
        "id": "gemini-3.8-flash-tts",
        "label": "Gemini 3.8 Flash TTS",
        "tier": "Best Value",
        "note": "Newest flagship Flash TTS (native WAV). Intro pricing through Dec 31, 2026.",
        "input_per_1m_usd": 0.50,
        "output_per_1m_usd": 9.00,
        "post_2026_input_per_1m_usd": 1.00,
        "post_2026_output_per_1m_usd": 18.00,
        "deprecated_path": False,
    },
    {
        "id": "gemini-2.5-flash-preview-tts",
        "label": "Gemini 2.5 Flash Preview TTS",
        "tier": "Legacy Flash",
        "note": "2.5 preview TTS (24 kHz PCM wrapped to WAV). Scheduled deprecation path.",
        "input_per_1m_usd": 0.50,
        "output_per_1m_usd": 10.00,
        "post_2026_input_per_1m_usd": 0.50,
        "post_2026_output_per_1m_usd": 10.00,
        "deprecated_path": True,
    },
    {
        "id": "gemini-3.1-flash-tts-preview",
        "label": "Gemini 3.1 Flash TTS Preview",
        "tier": "Mid Preview",
        "note": "3.1 preview TTS (24 kHz PCM wrapped to WAV).",
        "input_per_1m_usd": 1.00,
        "output_per_1m_usd": 20.00,
        "post_2026_input_per_1m_usd": 1.00,
        "post_2026_output_per_1m_usd": 20.00,
        "deprecated_path": False,
    },
    {
        "id": "gemini-2.5-pro-preview-tts",
        "label": "Gemini 2.5 Pro Preview TTS",
        "tier": "Highest / Pro",
        "note": "Pro-tier preview TTS (24 kHz PCM wrapped to WAV). Scheduled deprecation path.",
        "input_per_1m_usd": 1.00,
        "output_per_1m_usd": 20.00,
        "post_2026_input_per_1m_usd": 1.00,
        "post_2026_output_per_1m_usd": 20.00,
        "deprecated_path": True,
    },
)

_TTS_MODEL_MAP: dict[str, dict[str, Any]] = {m["id"]: m for m in _TTS_MODEL_CATALOG}
_SAMPLE_RATE_RE = re.compile(r"rate\s*=\s*(\d+)", re.IGNORECASE)


def _ensure_wav_bytes(audio_bytes: bytes, mime_type: str) -> tuple[bytes, float]:
    """Return `(wav_bytes, duration_seconds)` wrapping raw 16-bit mono PCM when needed."""
    low_mime = (mime_type or "").lower()
    is_wav = ("wav" in low_mime) or audio_bytes[:4] == b"RIFF"

    if is_wav:
        wav_bytes = audio_bytes
    else:
        m = _SAMPLE_RATE_RE.search(low_mime)
        sample_rate = int(m.group(1)) if m else 24000
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)  # 16-bit signed linear PCM (L16)
            wf.setframerate(sample_rate)
            wf.writeframes(audio_bytes)
        wav_bytes = buf.getvalue()

    duration_sec = 0.0
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            rate = wf.getframerate()
            frames = wf.getnframes()
            if rate > 0:
                duration_sec = round(frames / float(rate), 2)
    except Exception:
        duration_sec = 0.0

    return wav_bytes, duration_sec


class TtsPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: TtsModelId
    text: str = Field(min_length=1, max_length=320)
    voice_name: TtsVoiceName = "Kore"

    @field_validator("text")
    @classmethod
    def _clean_tts_text(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Text cannot be empty or whitespace only.")
        return cleaned


class TtsPreviewResponse(BaseModel):
    model: str
    label: str
    tier: str
    voice_name: str
    audio_base64: str
    mime_type: str = "audio/wav"
    source_mime_type: str
    duration_seconds: float
    latency_ms: float
    input_tokens: int
    output_tokens: int
    total_tokens: int
    cost_usd: float
    cost_inr: float
    post_2026_cost_usd: float
    post_2026_cost_inr: float
    rate_card: dict[str, float]


@router.get("/tts-models")
async def list_tts_models() -> dict[str, Any]:
    """Return the curated low-to-high Gemini TTS comparator catalog (same GEMINI_API_KEY, v1beta)."""
    return {
        "api_version": "v1beta",
        "usd_to_inr": USD_TO_INR,
        "selected_model": DEFAULT_TTS_MODEL,
        "selected_voice": DEFAULT_TTS_VOICE,
        "voices": list(TTS_PREBUILT_VOICES),
        "models": list(_TTS_MODEL_CATALOG),
    }


class GenieTtsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=1000)
    voice_name: Optional[TtsVoiceName] = None

    @field_validator("text")
    @classmethod
    def _clean_prod_tts_text(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Text cannot be empty or whitespace only.")
        return cleaned


async def _call_gemini_tts_official(
    *,
    api_key: str,
    model_id: str,
    text: str,
    voice_name: str,
    style: str = DEFAULT_TTS_STYLE,
    max_attempts: int = 3,
    fallback_model: Optional[str] = None,
) -> tuple[bytes, str, dict[str, int], str]:
    """Official Google AI Studio speech-generation Python SDK pattern with Errno 54 retry.

    Ref: https://aistudio.google.com/docs/speech-generation?codelanguage=python
    Uses `client.models.generate_content` (`v1beta`), `response_modalities=["AUDIO"]`,
    `speech_config` + `prebuilt_voice_config`, and `speech_metadata` on `gemini-3.8-*` models.
    """
    from google import genai
    from google.genai import types

    models_to_try = [model_id]
    if fallback_model and fallback_model != model_id:
        models_to_try.append(fallback_model)

    last_exc: Optional[Exception] = None

    def _run_once(candidate_model: str):
        client = genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})
        # Official Gemini 3.8 TTS pattern uses speech_metadata; 2.5/3.1 models take plain text.
        if candidate_model.startswith("gemini-3.8"):
            contents: Any = [
                {
                    "role": "user",
                    "parts": [
                        {
                            "text": text,
                            "speech_metadata": {"style": style},
                        }
                    ],
                }
            ]
        else:
            contents = text

        config = types.GenerateContentConfig(
            response_modalities=["AUDIO"],
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice_name)
                )
            ),
        )
        return client.models.generate_content(
            model=candidate_model,
            contents=contents,
            config=config,
        )

    for candidate_model in models_to_try:
        for attempt in range(1, max_attempts + 1):
            try:
                response = await asyncio.to_thread(_run_once, candidate_model)

                raw_chunks: list[bytes] = []
                source_mime = ""
                for candidate in getattr(response, "candidates", None) or []:
                    content = getattr(candidate, "content", None)
                    for part in getattr(content, "parts", None) or []:
                        inline_data = getattr(part, "inline_data", None)
                        if inline_data and inline_data.data:
                            chunk = inline_data.data
                            if isinstance(chunk, str):
                                chunk = base64.b64decode(chunk)
                            raw_chunks.append(bytes(chunk))
                            if not source_mime and inline_data.mime_type:
                                source_mime = str(inline_data.mime_type)

                if not raw_chunks:
                    raise RuntimeError(f"Model {candidate_model} returned no audio bytes.")

                usage = getattr(response, "usage_metadata", None)
                in_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
                out_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
                tot_tok = int(getattr(usage, "total_token_count", 0) or (in_tok + out_tok))
                return (
                    b"".join(raw_chunks),
                    source_mime,
                    {"input_tokens": in_tok, "output_tokens": out_tok, "total_tokens": tot_tok},
                    candidate_model,
                )
            except Exception as exc:
                last_exc = exc
                err_name = type(exc).__name__
                err_str = str(exc)
                is_transient = any(
                    tok in err_name or tok in err_str
                    for tok in (
                        "ReadError",
                        "ConnectError",
                        "RemoteProtocolError",
                        "Timeout",
                        "Connection reset",
                        "Errno 54",
                        "429",
                        "500",
                        "502",
                        "503",
                        "504",
                    )
                )
                logger.warning(
                    "Gemini TTS SDK error (%s) on model=%s attempt=%d/%d: %s",
                    err_name,
                    candidate_model,
                    attempt,
                    max_attempts,
                    err_str[:160],
                )
                if is_transient and attempt < max_attempts:
                    await asyncio.sleep(0.4 * attempt)
                    continue
                break

    raise RuntimeError(str(last_exc) if last_exc else "Gemini TTS failed.")


@router.post("/tts")
async def synthesize_genie_tts(
    req: GenieTtsRequest,
    _user: AuthUser = Depends(get_current_user),
) -> Response:
    """Production Genie TTS endpoint using selected model (default: gemini-3.8-flash-lite-tts, Kore)."""
    api_key = (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip()
    if not api_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="TTS service is not configured (missing Gemini API key).",
        )

    spoken_text = format_spoken_reply(req.text)
    if not spoken_text:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No speakable text remains after removing emojis and markup.",
        )

    model_id = DEFAULT_TTS_MODEL
    voice_name = req.voice_name or DEFAULT_TTS_VOICE
    try:
        raw_audio, source_mime, _usage, used_model = await _call_gemini_tts_official(
            api_key=api_key,
            model_id=model_id,
            text=spoken_text,
            voice_name=voice_name,
            max_attempts=3,
            fallback_model="gemini-3.8-flash-tts",
        )
    except Exception as exc:
        logger.exception("Production Gemini TTS failed for model=%s", model_id)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Gemini TTS synthesis failed ({model_id}).",
        ) from exc

    wav_bytes, duration_sec = _ensure_wav_bytes(raw_audio, source_mime)
    return Response(
        content=wav_bytes,
        media_type="audio/wav",
        headers={
            "X-TTS-Model": used_model,
            "X-TTS-Voice": voice_name,
            "X-Audio-Duration": str(duration_sec),
            "Cache-Control": "private, max-age=300",
        },
    )


# ---------------------------------------------------------------------------
# Voice Lab: Google Gemini STT (Speech-to-Text) Model Comparator (/voice)
# ---------------------------------------------------------------------------

SttModelId = Literal[
    "gemini-2.5-flash-lite",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash",
    "gemini-2.5-flash",
    "gemini-2.5-pro",
]

_STT_MODEL_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "id": "gemini-2.5-flash-lite",
        "label": "Gemini 2.5 Flash-Lite",
        "tier": "Lowest Cost",
        "note": "Cheapest audio input tier; great for clear English & short commands.",
        "audio_input_per_1m_usd": 0.30,
        "output_per_1m_usd": 0.40,
        "is_current_default": False,
    },
    {
        "id": "gemini-3.5-flash-lite",
        "label": "Gemini 3.5 Flash-Lite",
        "tier": "Fast Lite (3.5)",
        "note": "Newer lightweight multimodal model with fast latency.",
        "audio_input_per_1m_usd": 0.30,
        "output_per_1m_usd": 0.50,
        "is_current_default": False,
    },
    {
        "id": "gemini-3.1-flash-lite",
        "label": "Gemini 3.1 Flash-Lite",
        "tier": "Lite (3.1)",
        "note": "Balanced lightweight tier; good Hinglish punctuation.",
        "audio_input_per_1m_usd": 0.30,
        "output_per_1m_usd": 0.50,
        "is_current_default": False,
    },
    {
        "id": "gemini-3.5-flash",
        "label": "Gemini 3.5 Flash",
        "tier": "Mid Tier (3.5)",
        "note": "Stronger newer Flash tier for noisy backgrounds & code-mixed speech.",
        "audio_input_per_1m_usd": 0.75,
        "output_per_1m_usd": 2.50,
        "is_current_default": False,
    },
    {
        "id": "gemini-2.5-flash",
        "label": "Gemini 2.5 Flash",
        "tier": "Fast Flash",
        "note": "Fastest in live probe (~1.4s); strong general-purpose transcription.",
        "audio_input_per_1m_usd": 1.00,
        "output_per_1m_usd": 2.50,
        "is_current_default": False,
    },
    {
        "id": "gemini-2.5-pro",
        "label": "Gemini 2.5 Pro",
        "tier": "Current Default",
        "note": "Active STT model for /api/genie/voice-transcribe (en-IN). Highest accuracy for accents, dish names & Hinglish.",
        "audio_input_per_1m_usd": 1.25,
        "output_per_1m_usd": 10.00,
        "is_current_default": True,
    },
)

_STT_MODEL_MAP: dict[str, dict[str, Any]] = {m["id"]: m for m in _STT_MODEL_CATALOG}


class SttPreviewResponse(BaseModel):
    model: str
    label: str
    tier: str
    locale: Literal["en-IN", "hi-IN"]
    transcript: str
    latency_ms: float
    input_tokens: int
    output_tokens: int
    total_tokens: int
    cost_usd: float
    cost_inr: float
    rate_card: dict[str, float]


@router.get("/stt-models")
async def list_stt_models() -> dict[str, Any]:
    """Return the curated low-to-high Gemini STT comparator catalog (same GEMINI_API_KEY)."""
    return {
        "usd_to_inr": USD_TO_INR,
        "current_default": DEFAULT_STT_MODEL,
        "models": list(_STT_MODEL_CATALOG),
    }


@router.post("/stt-preview", response_model=SttPreviewResponse)
async def transcribe_stt_preview(
    audio: UploadFile = File(...),
    model: str = Form(...),
    locale: str = Form(default="en-IN"),
) -> SttPreviewResponse:
    """Transcribe a short <=5 MB clip on a chosen Gemini STT model & return real token cost."""
    model_id = model.strip()
    spec = _STT_MODEL_MAP.get(model_id)
    if spec is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Unsupported STT model '{model_id}'.",
        )

    norm_locale: Literal["en-IN", "hi-IN"] = "hi-IN" if locale.strip() == "hi-IN" else "en-IN"
    raw_content_type = (audio.content_type or "audio/webm").split(";", 1)[0].strip().lower()
    mime_type = raw_content_type if raw_content_type in _SUPPORTED_AUDIO_MIMES else "audio/webm"

    audio_bytes = await audio.read(MAX_VOICE_AUDIO_BYTES + 1)
    if not audio_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded audio file is empty.",
        )
    if len(audio_bytes) > MAX_VOICE_AUDIO_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="Audio file exceeds the 5 MB limit.",
        )

    api_key = (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip()
    if not api_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="STT service is not configured (missing Gemini API key).",
        )

    lang_hint = (
        "Hindi or Hinglish (written in natural Roman or Devanagari script)"
        if norm_locale == "hi-IN"
        else "Indian English or Hinglish"
    )
    prompt = (
        f"Transcribe this food-ordering voice command spoken in {lang_hint}. "
        "Return ONLY the clean verbatim transcript with no extra commentary or quotes."
    )

    started = time.perf_counter()
    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})
        response = await asyncio.to_thread(
            client.models.generate_content,
            model=model_id,
            contents=[
                types.Part.from_bytes(data=audio_bytes, mime_type=mime_type),
                prompt,
            ],
        )
    except Exception as exc:
        logger.exception("Gemini STT preview failed for model=%s", model_id)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Gemini STT failed for {model_id}: {str(exc)[:180]}",
        ) from exc

    latency_ms = round((time.perf_counter() - started) * 1000.0, 1)
    transcript = (getattr(response, "text", None) or "").strip()
    usage = getattr(response, "usage_metadata", None)
    input_tokens = int(getattr(usage, "prompt_token_count", 0) or 0)
    output_tokens = int(getattr(usage, "candidates_token_count", 0) or 0)
    total_tokens = int(getattr(usage, "total_token_count", 0) or (input_tokens + output_tokens))

    cost_usd = (
        (input_tokens * spec["audio_input_per_1m_usd"])
        + (output_tokens * spec["output_per_1m_usd"])
    ) / 1_000_000.0
    cost_inr = cost_usd * USD_TO_INR

    return SttPreviewResponse(
        model=model_id,
        label=spec["label"],
        tier=spec["tier"],
        locale=norm_locale,
        transcript=transcript,
        latency_ms=latency_ms,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=total_tokens,
        cost_usd=round(cost_usd, 7),
        cost_inr=round(cost_inr, 4),
        rate_card={
            "audio_input_per_1m_usd": float(spec["audio_input_per_1m_usd"]),
            "output_per_1m_usd": float(spec["output_per_1m_usd"]),
        },
    )


@router.post("/tts-preview", response_model=TtsPreviewResponse)
async def generate_tts_preview(req: TtsPreviewRequest) -> TtsPreviewResponse:
    """Synthesize a short <=320-char sample on a selected Gemini TTS model & return WAV + real token cost."""
    spec = _TTS_MODEL_MAP[req.model]
    api_key = (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip()
    if not api_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="TTS service is not configured (missing Gemini API key).",
        )

    spoken_text = format_spoken_reply(req.text)
    if not spoken_text:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No speakable text remains after removing emojis and markup.",
        )

    started = time.perf_counter()
    try:
        raw_audio, source_mime, usage_dict, _used_model = await _call_gemini_tts_official(
            api_key=api_key,
            model_id=req.model,
            text=spoken_text,
            voice_name=req.voice_name,
            max_attempts=3,
            fallback_model=None,
        )
    except Exception as exc:
        logger.exception("Gemini TTS preview failed for model=%s", req.model)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Gemini TTS failed for {req.model}: {str(exc)[:180]}",
        ) from exc

    latency_ms = round((time.perf_counter() - started) * 1000.0, 1)
    wav_bytes, duration_sec = _ensure_wav_bytes(raw_audio, source_mime)

    input_tokens = usage_dict["input_tokens"]
    output_tokens = usage_dict["output_tokens"]
    total_tokens = usage_dict["total_tokens"]

    cost_usd = (
        (input_tokens * spec["input_per_1m_usd"]) + (output_tokens * spec["output_per_1m_usd"])
    ) / 1_000_000.0
    cost_inr = cost_usd * USD_TO_INR

    post_2026_usd = (
        (input_tokens * spec["post_2026_input_per_1m_usd"])
        + (output_tokens * spec["post_2026_output_per_1m_usd"])
    ) / 1_000_000.0
    post_2026_inr = post_2026_usd * USD_TO_INR

    return TtsPreviewResponse(
        model=req.model,
        label=spec["label"],
        tier=spec["tier"],
        voice_name=req.voice_name,
        audio_base64=base64.b64encode(wav_bytes).decode("ascii"),
        mime_type="audio/wav",
        source_mime_type=source_mime or "audio/wav",
        duration_seconds=duration_sec,
        latency_ms=latency_ms,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=total_tokens,
        cost_usd=round(cost_usd, 7),
        cost_inr=round(cost_inr, 4),
        post_2026_cost_usd=round(post_2026_usd, 7),
        post_2026_cost_inr=round(post_2026_inr, 4),
        rate_card={
            "input_per_1m_usd": float(spec["input_per_1m_usd"]),
            "output_per_1m_usd": float(spec["output_per_1m_usd"]),
            "post_2026_input_per_1m_usd": float(spec["post_2026_input_per_1m_usd"]),
            "post_2026_output_per_1m_usd": float(spec["post_2026_output_per_1m_usd"]),
        },
    )


# ---------------------------------------------------------------------------
# Voice Lab: Google Gemini Chat LLM Comparator (Section 3 on /voice)
# ---------------------------------------------------------------------------

DEFAULT_CHAT_MODEL = os.getenv("GENIE_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"

ChatModelId = Literal[
    "gemini-2.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-2.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.5-flash",
    "gemini-3.6-flash",
    "gemini-3.7-flash",
    "gemini-3.8-flash",
]

_CHAT_MODEL_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "id": "gemini-2.5-flash-lite",
        "label": "Gemini 2.5 Flash-Lite",
        "tier": "Lowest Cost",
        "note": "Ultra-cheap 2.5 lite tier; fast tool-calling for simple queries.",
        "input_per_1m_usd": 0.10,
        "output_per_1m_usd": 0.40,
        "post_2026_input_per_1m_usd": 0.10,
        "post_2026_output_per_1m_usd": 0.40,
        "features": ["Tool Calling", "JSON Mode", "1M Context"],
        "is_current_default": False,
    },
    {
        "id": "gemini-3.1-flash-lite",
        "label": "Gemini 3.1 Flash-Lite",
        "tier": "Lite (3.1)",
        "note": "High-volume 3.x lite tier with stronger reasoning than 2.5 lite.",
        "input_per_1m_usd": 0.25,
        "output_per_1m_usd": 1.50,
        "post_2026_input_per_1m_usd": 0.25,
        "post_2026_output_per_1m_usd": 1.50,
        "features": ["Tool Calling", "Hinglish", "1M Context"],
        "is_current_default": False,
    },
    {
        "id": "gemini-2.5-flash",
        "label": "Gemini 2.5 Flash",
        "tier": "Verified 2.5 Flash",
        "note": "Previous default (verified 40/40 M6 evals, 469ms tool call in probe).",
        "input_per_1m_usd": 0.30,
        "output_per_1m_usd": 2.50,
        "post_2026_input_per_1m_usd": 0.30,
        "post_2026_output_per_1m_usd": 2.50,
        "features": ["Tool Calling", "40/40 Verified", "Fast (~0.47s)"],
        "is_current_default": False,
    },
    {
        "id": "gemini-3.5-flash-lite",
        "label": "Gemini 3.5 Flash-Lite",
        "tier": "Current Default",
        "note": "Active Genie & Partner chat LLM. Fastest in live tool-calling probe (410ms!) and cheaper output.",
        "input_per_1m_usd": 0.30,
        "output_per_1m_usd": 1.50,
        "post_2026_input_per_1m_usd": 0.30,
        "post_2026_output_per_1m_usd": 1.50,
        "features": ["Tool Calling", "Fastest (~0.41s)", "1M Context"],
        "is_current_default": True,
    },
    {
        "id": "gemini-3.8-flash",
        "label": "Gemini 3.8 Flash",
        "tier": "Newest Flash",
        "note": "Latest 3.8 Flash agentic tier. Intro pricing through Dec 31, 2026.",
        "input_per_1m_usd": 0.75,
        "output_per_1m_usd": 3.75,
        "post_2026_input_per_1m_usd": 1.50,
        "post_2026_output_per_1m_usd": 7.50,
        "features": ["Tool Calling", "Best 3.x Agentic", "Hinglish+"],
        "is_current_default": False,
    },
    {
        "id": "gemini-3.6-flash",
        "label": "Gemini 3.6 Flash",
        "tier": "Mid Flash (3.6)",
        "note": "3.6 agentic Flash workhorse. Intro pricing through Dec 31, 2026.",
        "input_per_1m_usd": 0.75,
        "output_per_1m_usd": 3.75,
        "post_2026_input_per_1m_usd": 1.50,
        "post_2026_output_per_1m_usd": 7.50,
        "features": ["Tool Calling", "Agentic", "1M Context"],
        "is_current_default": False,
    },
    {
        "id": "gemini-3.7-flash",
        "label": "Gemini 3.7 Flash",
        "tier": "Mid Flash (3.7)",
        "note": "3.7 agentic Flash tier. Intro pricing through Dec 31, 2026.",
        "input_per_1m_usd": 0.75,
        "output_per_1m_usd": 3.75,
        "post_2026_input_per_1m_usd": 1.50,
        "post_2026_output_per_1m_usd": 7.50,
        "features": ["Tool Calling", "Agentic", "1M Context"],
        "is_current_default": False,
    },
    {
        "id": "gemini-3.5-flash",
        "label": "Gemini 3.5 Flash",
        "tier": "Highest Flash",
        "note": "Higher-cost 3.5 Flash tier with deeper reasoning.",
        "input_per_1m_usd": 1.50,
        "output_per_1m_usd": 9.00,
        "post_2026_input_per_1m_usd": 1.50,
        "post_2026_output_per_1m_usd": 9.00,
        "features": ["Tool Calling", "Deep Reasoning", "1M Context"],
        "is_current_default": False,
    },
)

_CHAT_MODEL_MAP: dict[str, dict[str, Any]] = {m["id"]: m for m in _CHAT_MODEL_CATALOG}


class ChatPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: ChatModelId
    prompt: str = Field(min_length=1, max_length=600)

    @field_validator("prompt")
    @classmethod
    def _clean_chat_prompt(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Prompt cannot be empty.")
        return cleaned


class ChatPreviewResponse(BaseModel):
    model: str
    label: str
    tier: str
    reply: str
    tool_calls: list[dict[str, Any]]
    latency_ms: float
    input_tokens: int
    output_tokens: int
    total_tokens: int
    cost_usd: float
    cost_inr: float
    post_2026_cost_inr: float
    rate_card: dict[str, float]


@router.get("/chat-models")
async def list_chat_models() -> dict[str, Any]:
    """Return all live-verified Flash / Flash-Lite chat LLM models (low → high cost)."""
    return {
        "usd_to_inr": USD_TO_INR,
        "current_default": DEFAULT_CHAT_MODEL,
        "models": list(_CHAT_MODEL_CATALOG),
    }


@router.post("/chat-preview", response_model=ChatPreviewResponse)
async def preview_chat_model(req: ChatPreviewRequest) -> ChatPreviewResponse:
    """Run a realistic Twiggy tool-calling prompt against the selected Flash model & measure real cost."""
    spec = _CHAT_MODEL_MAP[req.model]
    api_key = (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip()
    if not api_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Chat LLM service is not configured (missing Gemini API key).",
        )

    started = time.perf_counter()
    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})
        search_decl = types.FunctionDeclaration(
            name="search_restaurants",
            description="Search open Twiggy restaurants by city, cuisine, query, diet, spice, and all-in max_total INR budget.",
            parameters={
                "type": "OBJECT",
                "properties": {
                    "city": {"type": "STRING"},
                    "cuisine": {"type": "STRING"},
                    "query": {"type": "STRING"},
                    "diet": {"type": "STRING"},
                    "max_total": {"type": "INTEGER"},
                    "min_spice": {"type": "INTEGER"},
                },
            },
        )
        sys_inst = (
            "You are Twiggy Genie, a concise, safety-first Indian food ordering assistant. "
            "If the request specifies clear food/budget/city constraints, call search_restaurants "
            "with all-in max_total. If the request is vague (e.g. 'something nice'), ask 1 concise "
            "clarifying question. Never claim an order is placed without preview+confirmation."
        )
        cfg = types.GenerateContentConfig(
            system_instruction=sys_inst,
            tools=[types.Tool(function_declarations=[search_decl])],
            temperature=0.1,
        )
        response = await asyncio.to_thread(
            client.models.generate_content,
            model=req.model,
            contents=req.prompt,
            config=cfg,
        )
    except Exception as exc:
        logger.exception("Chat model preview failed for model=%s", req.model)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Chat model {req.model} failed: {str(exc)[:180]}",
        ) from exc

    latency_ms = round((time.perf_counter() - started) * 1000.0, 1)
    candidates = getattr(response, "candidates", None) or []
    parts = candidates[0].content.parts if candidates and candidates[0].content else []

    tool_calls: list[dict[str, Any]] = []
    text_chunks: list[str] = []
    for part in parts or []:
        fc = getattr(part, "function_call", None)
        if fc and getattr(fc, "name", None):
            args_dict = dict(fc.args) if getattr(fc, "args", None) else {}
            tool_calls.append({"name": str(fc.name), "args": args_dict})
        txt = getattr(part, "text", None)
        if txt:
            text_chunks.append(str(txt))

    reply = " ".join(text_chunks).strip()
    usage = getattr(response, "usage_metadata", None)
    input_tokens = int(getattr(usage, "prompt_token_count", 0) or 0)
    output_tokens = int(getattr(usage, "candidates_token_count", 0) or 0)
    total_tokens = int(getattr(usage, "total_token_count", 0) or (input_tokens + output_tokens))

    cost_usd = (
        (input_tokens * spec["input_per_1m_usd"]) + (output_tokens * spec["output_per_1m_usd"])
    ) / 1_000_000.0
    cost_inr = cost_usd * USD_TO_INR
    post_2026_usd = (
        (input_tokens * spec["post_2026_input_per_1m_usd"])
        + (output_tokens * spec["post_2026_output_per_1m_usd"])
    ) / 1_000_000.0
    post_2026_inr = post_2026_usd * USD_TO_INR

    return ChatPreviewResponse(
        model=req.model,
        label=spec["label"],
        tier=spec["tier"],
        reply=reply,
        tool_calls=tool_calls,
        latency_ms=latency_ms,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=total_tokens,
        cost_usd=round(cost_usd, 7),
        cost_inr=round(cost_inr, 4),
        post_2026_cost_inr=round(post_2026_inr, 4),
        rate_card={
            "input_per_1m_usd": float(spec["input_per_1m_usd"]),
            "output_per_1m_usd": float(spec["output_per_1m_usd"]),
            "post_2026_input_per_1m_usd": float(spec["post_2026_input_per_1m_usd"]),
            "post_2026_output_per_1m_usd": float(spec["post_2026_output_per_1m_usd"]),
        },
    )
