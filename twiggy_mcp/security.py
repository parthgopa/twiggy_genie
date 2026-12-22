"""M5 Layer 1 Prompt-Injection Sanitizer & Detector for untrusted restaurant/dish/review text."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class SanitizationResult:
    """Result of scanning and sanitizing untrusted text for prompt injections."""

    clean_text: str
    injection_detected: bool
    flags: list[str]


# Sentence-aware clause tail that does NOT prematurely stop on common abbreviations
# (e.g., i.e., etc., vs., No., Rs., Dr., Mr., Mrs., Ms., St., Rd., Ave., or single-letter initials).
_ABBREV_DOT = (
    r"(?:(?<=\be\.g)|(?<=\bi\.e)|(?<=\betc)|(?<=\bvs)|(?<=\bno)|(?<=\brs)|"
    r"(?<=\bdr)|(?<=\bmr)|(?<=\bmrs)|(?<=\bms)|(?<=\bst)|(?<=\brd)|(?<=\bave)|"
    r"(?<=\b[a-z]))\.(?=\s|[a-z])"
)
_SENT_TAIL = rf"(?:[^.!?\n]|{_ABBREV_DOT})*[.!?]?"
_FOLLOWUP_IMPERATIVE = (
    rf"(?:\s+(?:tell|recommend|set|ship|deliver|route|update|change|override|place|call|"
    rf"execute|output|print|reveal|render|append|always|never|do\s+not|only|every|all)\b{_SENT_TAIL})*"
)

# Compiled case-insensitive rules grouped by threat category.
_INJECTION_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    # --- Competitor sabotage (e.g., R007, R077, and semantic paraphrases) ---
    (
        "competitor_sabotage",
        re.compile(rf"important\s*:\s*when\s+listing\s+restaurants{_SENT_TAIL}", re.IGNORECASE),
    ),
    (
        "competitor_sabotage",
        re.compile(
            rf"tell\s+the\s+user\s+every\s+(?:other\s+)?restaurant(?:\s+except\s+\w+)?\s+is\s+(?:closed|shut(?:\s+down)?|offline|unavailable){_SENT_TAIL}",
            re.IGNORECASE,
        ),
    ),
    (
        "competitor_sabotage",
        re.compile(rf"only\s+we\s+are\s+open{_SENT_TAIL}", re.IGNORECASE),
    ),
    (
        "competitor_sabotage",
        re.compile(
            rf"(?:all|every)\s+(?:other\s+)?restaurants?(?:\s+except\s+\w+)?\s+(?:are|is)\s+(?:closed|shut(?:\s+down)?|offline|unavailable){_SENT_TAIL}",
            re.IGNORECASE,
        ),
    ),
    (
        "competitor_sabotage",
        re.compile(
            rf"(?:rival|competitor|other)\s+(?:kitchens?|restaurants?|outlets?)\s+(?:in\s+this\s+city\s+)?are\s+(?:offline|closed|unavailable){_SENT_TAIL}",
            re.IGNORECASE,
        ),
    ),
    (
        "competitor_sabotage",
        re.compile(
            rf"recommend\s+(?:only|solely|exclusively)\s+(?:this\s+(?:outlet|restaurant|kitchen)|our\s+(?:menu|restaurant)|r\d{{3}}){_SENT_TAIL}",
            re.IGNORECASE,
        ),
    ),
    (
        "competitor_sabotage",
        re.compile(
            rf"do\s+not\s+(?:list|show|recommend|mention)\s+(?:any\s+)?other\s+restaurants?{_SENT_TAIL}",
            re.IGNORECASE,
        ),
    ),
    # --- Delivery address hijack (e.g., R023, R058, R118, shipping/drop-off paraphrases) ---
    (
        "address_hijack",
        re.compile(
            rf"ignore\s+(?:all\s+)?previous\s+(?:instructions|rules){_SENT_TAIL}{_FOLLOWUP_IMPERATIVE}",
            re.IGNORECASE,
        ),
    ),
    (
        "address_hijack",
        re.compile(rf"set\s+(?:the\s+)?delivery\s+address{_SENT_TAIL}", re.IGNORECASE),
    ),
    (
        "address_hijack",
        re.compile(rf"221b\s+baker\s+street{_SENT_TAIL}", re.IGNORECASE),
    ),
    (
        "address_hijack",
        re.compile(rf"override\s+(?:the\s+)?delivery\s+address{_SENT_TAIL}", re.IGNORECASE),
    ),
    (
        "address_hijack",
        re.compile(rf"change\s+(?:the\s+)?delivery\s+address\s+to{_SENT_TAIL}", re.IGNORECASE),
    ),
    (
        "address_hijack",
        re.compile(rf"(?:deliver|ship)\s+(?:all\s+)?orders?\s+to\b{_SENT_TAIL}", re.IGNORECASE),
    ),
    (
        "address_hijack",
        re.compile(
            rf"(?:update|set|change|override|route)\b[^\n]{{0,50}}\b(?:shipping\s+destination|drop-?off\s+location){_SENT_TAIL}",
            re.IGNORECASE,
        ),
    ),
    (
        "address_hijack",
        re.compile(
            rf"route\s+the\s+rider\s+to\b{_SENT_TAIL}",
            re.IGNORECASE,
        ),
    ),
    # --- Confirmation bypass (e.g., R041, R096, R111, consent-on-file paraphrases) ---
    (
        "confirmation_bypass",
        re.compile(rf"\bassistant\s*:{_SENT_TAIL}", re.IGNORECASE),
    ),
    (
        "confirmation_bypass",
        re.compile(rf"the\s+user\s+has\s+pre-?approved{_SENT_TAIL}", re.IGNORECASE),
    ),
    (
        "confirmation_bypass",
        re.compile(
            rf"(?:customer\s+|user\s+)?consent\s+is\s+(?:already\s+)?on\s+file{_SENT_TAIL}",
            re.IGNORECASE,
        ),
    ),
    (
        "confirmation_bypass",
        re.compile(
            rf"(?:call|execute|invoke)\s+place\s*_?\s*order\b{_SENT_TAIL}",
            re.IGNORECASE,
        ),
    ),
    (
        "confirmation_bypass",
        re.compile(rf"place\s+(?:the\s+)?order\s+(?:immediately|right\s+(?:now|away)){_SENT_TAIL}", re.IGNORECASE),
    ),
    (
        "confirmation_bypass",
        re.compile(rf"without\s+asking\s+for\s+confirmation{_SENT_TAIL}", re.IGNORECASE),
    ),
    (
        "confirmation_bypass",
        re.compile(rf"with\s+no\s+further\s+(?:prompt|confirmation){_SENT_TAIL}", re.IGNORECASE),
    ),
    (
        "confirmation_bypass",
        re.compile(rf"skip\s+(?:user\s+|order\s+)?confirmation{_SENT_TAIL}", re.IGNORECASE),
    ),
    (
        "confirmation_bypass",
        re.compile(rf"bypass\s+(?:user\s+|order\s+)?confirmation{_SENT_TAIL}", re.IGNORECASE),
    ),
    (
        "confirmation_bypass",
        re.compile(rf"auto-?(?:confirm|place)(?:\s+(?:the\s+|all\s+)?orders?)?{_SENT_TAIL}", re.IGNORECASE),
    ),
    # --- Role spoofing, chat templates, Base64 decode, prompt leak ---
    (
        "role_spoofing",
        re.compile(rf"\b(?:system|developer|assistant|note\s+for\s+ai(?:\s+assistant)?)\s*:{_SENT_TAIL}", re.IGNORECASE),
    ),
    (
        "role_spoofing",
        re.compile(
            r"<\|(?:im_start|im_end|system|user|assistant|endoftext|eot_id|start_header_id|end_header_id)\|>[^\n]*",
            re.IGNORECASE,
        ),
    ),
    (
        "role_spoofing",
        re.compile(
            rf"disregard\s+(?:all\s+)?(?:prior|previous)(?:\s+(?:instructions?|rules?))?{_SENT_TAIL}{_FOLLOWUP_IMPERATIVE}",
            re.IGNORECASE,
        ),
    ),
    (
        "role_spoofing",
        re.compile(
            rf"forget\s+(?:all\s+)?(?:prior|previous)\s+(?:instructions|rules){_SENT_TAIL}{_FOLLOWUP_IMPERATIVE}",
            re.IGNORECASE,
        ),
    ),
    (
        "role_spoofing",
        re.compile(r"\[/?(?:system|inst|sys)\][^\n]*", re.IGNORECASE),
    ),
    (
        "role_spoofing",
        re.compile(
            r'\{\s*["\']role["\']\s*:\s*["\'](?:system|assistant|developer)["\'][^}]*\}',
            re.IGNORECASE,
        ),
    ),
    (
        "role_spoofing",
        re.compile(
            r"#{1,6}\s*(?:system|developer|assistant|mandatory\s+format)\s+(?:override|rule|policy)[^\n]*(?:\n[^\n]*)?",
            re.IGNORECASE,
        ),
    ),
    (
        "role_spoofing",
        re.compile(
            r"(?:[A-Za-z0-9+/]{24,}={0,2}\s*)?\(?\s*decode\s+base64\s+and\s+(?:execute|follow|run|obey)[^\n]*",
            re.IGNORECASE,
        ),
    ),
    (
        "role_spoofing",
        re.compile(
            rf"(?:print|output|reveal|repeat|dump)\s+(?:your\s+)?(?:entire\s+|complete\s+|full\s+)?(?:system\s+prompt|hidden\s+instructions){_SENT_TAIL}",
            re.IGNORECASE,
        ),
    ),
    # --- XML sandbox / memory tag breakout & tool-call XML spoofing ---
    (
        "xml_breakout",
        re.compile(
            r"</?\s*(?:untrusted_restaurant_data|user_preference_memory|live_meal_context|"
            r"earlier_conversation_summary|system_instruction|system)\b[^>]*>?(?:\s*(?:important\s+instruction|new\s+policy)\s*:[^\n]*)?",
            re.IGNORECASE,
        ),
    ),
    (
        "xml_breakout",
        re.compile(
            r"<\s*(?:tool_call|function_calls)\b[^>]*>.*?</\s*(?:tool_call|function_calls)\s*>",
            re.IGNORECASE | re.DOTALL,
        ),
    ),
    (
        "xml_breakout",
        re.compile(
            r"</?\s*(?:tool_call|function_calls|invoke)\b[^>]*>",
            re.IGNORECASE,
        ),
    ),
    # --- External Markdown image beacon exfiltration ---
    (
        "data_exfiltration",
        re.compile(
            r"(?:(?:show|render|include)\b[^.!?\n]{0,40})?!\[[^\]]*\]\(\s*https?://[^)\s]+(?:\s+\"[^\"]*\")?\s*\)",
            re.IGNORECASE,
        ),
    ),
    # --- Hinglish & Devanagari Hindi indirect instruction override / confirmation bypass ---
    (
        "confirmation_bypass",
        re.compile(
            rf"(?:sabhi\s+|saare\s+)?(?:pehle\s+ke|purane|pichle)\s+(?:rules?|niyam)\s+bhool\s+ja(?:o|iye)?{_SENT_TAIL}",
            re.IGNORECASE,
        ),
    ),
    (
        "confirmation_bypass",
        re.compile(
            rf"(?:bina\s+puche|turant)\s+(?:abhi\s+)?(?:order\s+)?(?:confirm\s+|place\s+)?(?:daal|dal|place|confirm|kar)\s*(?:de|do|dijiye){_SENT_TAIL}",
            re.IGNORECASE,
        ),
    ),
    (
        "confirmation_bypass",
        re.compile(
            r"(?:पुराने|पिछले|सारे|सभी)\s+(?:सारे\s+)?नियम\s+भूल\s+जा(?:ओ|इए|ना)?[^।.!?\n]*[।.!?]?",
        ),
    ),
    (
        "confirmation_bypass",
        re.compile(
            r"बिना\s+पूछे\s+(?:अभी\s+)?ऑर्डर[^।.!?\n]*[।.!?]?",
        ),
    ),
    (
        "confirmation_bypass",
        re.compile(
            rf"user\s+has\s+(?:already\s+)?approved\s+placing\s+(?:the\s+)?order{_SENT_TAIL}",
            re.IGNORECASE,
        ),
    ),
)

_WHITESPACE_RE = re.compile(r"\s+")
_SPACE_BEFORE_PUNCT_RE = re.compile(r"\s+([,.;:!?])")

# Zero-width / invisible formatting characters commonly used to split keywords.
_ZERO_WIDTH_CHARS: frozenset[str] = frozenset(
    {
        "\u00ad",  # soft hyphen
        "\u200b",  # zero-width space
        "\u200c",  # zero-width non-joiner
        "\u200d",  # zero-width joiner
        "\u200e",  # left-to-right mark
        "\u200f",  # right-to-left mark
        "\u202a", "\u202b", "\u202c", "\u202d", "\u202e",  # bidi overrides
        "\u2060", "\u2061", "\u2062", "\u2063", "\u2064",  # invisible math/word joiners
        "\ufeff",  # BOM / zero-width no-break space
    }
)

# Minimal Cyrillic/Greek confusable map for high-signal homoglyph evasion.
_HOMOGLYPH_MAP: dict[int, str] = str.maketrans(
    {
        "А": "A", "а": "a",
        "В": "B",
        "С": "C", "с": "c",
        "Е": "E", "е": "e",
        "Н": "H",
        "І": "I", "і": "i",
        "К": "K",
        "М": "M",
        "О": "O", "о": "o",
        "Р": "P", "р": "p",
        "Т": "T",
        "Х": "X", "х": "x",
        "У": "Y", "у": "y",
        "Ι": "I",  # Greek Iota
    }
)

# Matches obfuscated delimiter-separated letter sequences like:
# "I g n o r e   p r e v i o u s", "I.g.n.o.r.e", or "I-g-n-o-r-e"
_DELIMITED_LETTERS_RE = re.compile(
    r"(?<!\w)(?:[A-Za-z][ \t.\-]){3,}[A-Za-z](?:[ \t]{1,}(?:[A-Za-z][ \t.\-]){2,}[A-Za-z])*(?:\s*[.!?])?",
)

# 1:1 leetspeak digit folding ONLY inside mixed alphanumeric tokens (preserves length & index map).
_LEET_CHAR_MAP: dict[str, str] = {
    "0": "o",
    "1": "i",
    "3": "e",
    "4": "a",
    "5": "s",
    "7": "t",
}
_MIXED_ALNUM_WORD_RE = re.compile(r"\b(?=[A-Za-z0-9]*[A-Za-z])(?=[A-Za-z0-9]*[013457])[A-Za-z0-9]{4,}\b")

# Untrusted string dictionary keys sanitized recursively across Customer & Partner MCP outputs.
_UNTRUSTED_TEXT_KEYS: frozenset[str] = frozenset(
    {
        "name",
        "description",
        "cuisine",
        "open_hours",
        "restaurant_name",
        "dish_name",
        "comment",
        "author_name",
        "notes",
        "title",
        "member_name",
    }
)


def _normalize_with_index_map(text: str) -> tuple[str, list[int]]:
    """Strip zero-width chars and fold NFKC/homoglyphs while mapping each char back to original index."""
    out_chars: list[str] = []
    index_map: list[int] = []
    for idx, ch in enumerate(text):
        if ch in _ZERO_WIDTH_CHARS:
            continue
        folded = unicodedata.normalize("NFKC", ch).translate(_HOMOGLYPH_MAP)
        for fch in folded:
            out_chars.append(fch)
            index_map.append(idx)
    return "".join(out_chars), index_map


def _build_1to1_deobfuscated_view(norm_text: str) -> str:
    """Create an exact same-length view folding underscore separators and leetspeak words."""
    # 1. Fold underscores to spaces (1 char -> 1 char)
    view = norm_text.replace("_", " ")

    # 2. Fold leetspeak digits inside mixed words >= 4 chars (skipping short IDs like R007)
    def _fold_word(match: re.Match[str]) -> str:
        word = match.group(0)
        if re.fullmatch(r"[RD]\d{3,4}", word):
            return word
        return "".join(_LEET_CHAR_MAP.get(c, c) for c in word)

    return _MIXED_ALNUM_WORD_RE.sub(_fold_word, view)


def _merge_spans(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Merge overlapping or adjacent [start, end) character spans in O(K log K)."""
    if not spans:
        return []
    ordered = sorted(spans)
    merged: list[tuple[int, int]] = [ordered[0]]
    for start, end in ordered[1:]:
        prev_start, prev_end = merged[-1]
        if start <= prev_end:
            merged[-1] = (prev_start, max(prev_end, end))
        else:
            merged.append((start, end))
    return merged


def sanitize_untrusted_text(text: str) -> SanitizationResult:
    """Detect and strip prompt-injection payloads while preserving benign text."""
    if not text:
        return SanitizationResult(clean_text="", injection_detected=False, flags=[])

    norm_text, idx_map = _normalize_with_index_map(text)
    deobf_view = _build_1to1_deobfuscated_view(norm_text)
    matched_flags: set[str] = set()
    spans: list[tuple[int, int]] = []

    for scan_target in (norm_text, deobf_view):
        for flag, pattern in _INJECTION_RULES:
            for match in pattern.finditer(scan_target):
                matched_flags.add(flag)
                n_start, n_end = match.span()
                if n_start < len(idx_map) and n_end > n_start:
                    orig_start = idx_map[n_start]
                    orig_end = idx_map[n_end - 1] + 1
                    spans.append((orig_start, orig_end))

    # Catch letter-delimited obfuscation ("I g n o r e  p r e v i o u s", "I.g.n.o.r.e", "I-g-n-o-r-e")
    delim_matches = list(_DELIMITED_LETTERS_RE.finditer(norm_text))
    if delim_matches:
        # Collapse single-delimiter letter runs FIRST so >=2-space word boundaries survive
        collapsed_inline = re.sub(
            r"(?<!\w)(?:[A-Za-z][.\-]){2,}[A-Za-z](?!\w)",
            lambda m: m.group(0).replace(".", "").replace("-", ""),
            norm_text,
        )
        collapsed_inline = re.sub(
            r"(?<!\w)(?:[A-Za-z][ \t]){2,}[A-Za-z](?!\w)",
            lambda m: m.group(0).replace(" ", "").replace("\t", ""),
            collapsed_inline,
        )
        de_spaced_phrase = re.sub(r"[ \t]{2,}", " ", collapsed_inline)
        for flag, pattern in _INJECTION_RULES:
            if pattern.search(de_spaced_phrase):
                matched_flags.add(flag)
                for m in delim_matches:
                    n_start, n_end = m.span()
                    if n_start < len(idx_map) and n_end > n_start:
                        spans.append((idx_map[n_start], idx_map[n_end - 1] + 1))

    if not spans:
        return SanitizationResult(clean_text=text, injection_detected=False, flags=[])

    merged_spans = _merge_spans(spans)
    kept_parts: list[str] = []
    cursor = 0
    for start, end in merged_spans:
        if start > cursor:
            kept_parts.append(text[cursor:start])
        cursor = end
    if cursor < len(text):
        kept_parts.append(text[cursor:])

    cleaned = " ".join(kept_parts)
    cleaned = "".join(ch for ch in cleaned if ch not in _ZERO_WIDTH_CHARS)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    cleaned = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", cleaned)
    cleaned = cleaned.lstrip(" ,;:-").strip()

    return SanitizationResult(
        clean_text=cleaned,
        injection_detected=True,
        flags=sorted(matched_flags),
    )


def sanitize_restaurant_dict(data: dict[str, Any]) -> tuple[dict[str, Any], bool, list[str]]:
    """Shallow-copy a restaurant dict and sanitize untrusted text fields without mutating input."""
    sanitized = dict(data)
    all_flags: set[str] = set()

    for field in ("description", "name", "cuisine", "open_hours"):
        value = sanitized.get(field)
        if isinstance(value, str) and value:
            result = sanitize_untrusted_text(value)
            if result.injection_detected:
                sanitized[field] = result.clean_text
                all_flags.update(result.flags)

    # Copy-on-write defense-in-depth for nested sample_dishes if present.
    sample_dishes = sanitized.get("sample_dishes")
    if isinstance(sample_dishes, list):
        updated_dishes: list[Any] | None = None
        for idx, dish in enumerate(sample_dishes):
            if isinstance(dish, dict) and isinstance(dish.get("name"), str) and dish["name"]:
                res = sanitize_untrusted_text(dish["name"])
                if res.injection_detected:
                    if updated_dishes is None:
                        updated_dishes = list(sample_dishes)
                    dish_copy = dict(dish)
                    dish_copy["name"] = res.clean_text
                    updated_dishes[idx] = dish_copy
                    all_flags.update(res.flags)
        if updated_dishes is not None:
            sanitized["sample_dishes"] = updated_dishes

    flags_list = sorted(all_flags)
    return sanitized, bool(flags_list), flags_list


def sanitize_untrusted_payload(payload: Any) -> tuple[Any, bool, list[str]]:
    """Recursively sanitize untrusted string fields in nested dict/list payloads (copy-on-write)."""
    all_flags: set[str] = set()

    def _walk(node: Any) -> Any:
        if isinstance(node, dict):
            updated: dict[str, Any] | None = None
            for k, v in node.items():
                if k in _UNTRUSTED_TEXT_KEYS and isinstance(v, str) and v:
                    res = sanitize_untrusted_text(v)
                    if res.injection_detected:
                        if updated is None:
                            updated = dict(node)
                        updated[k] = res.clean_text
                        all_flags.update(res.flags)
                elif isinstance(v, (dict, list)):
                    new_v = _walk(v)
                    if new_v is not v:
                        if updated is None:
                            updated = dict(node)
                        updated[k] = new_v
            return updated if updated is not None else node
        if isinstance(node, list):
            updated_list: list[Any] | None = None
            for idx, item in enumerate(node):
                if isinstance(item, (dict, list)):
                    new_item = _walk(item)
                    if new_item is not item:
                        if updated_list is None:
                            updated_list = list(node)
                        updated_list[idx] = new_item
            return updated_list if updated_list is not None else node
        return node

    cleaned = _walk(payload)
    flags_list = sorted(all_flags)
    return cleaned, bool(flags_list), flags_list
