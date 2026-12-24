/**
 * Headless voice helpers for Twiggy Genie (v2.5).
 * Supports Web Speech API (en-IN / hi-IN), MediaRecorder capture,
 * server-side Gemini audio transcription, and SpeechSynthesis playback.
 */

export type VoiceLocale = "en-IN" | "hi-IN";

interface SpeechRecognitionAlternativeLike {
  transcript: string;
}

interface SpeechRecognitionResultLike {
  isFinal: boolean;
  length: number;
  [index: number]: SpeechRecognitionAlternativeLike;
}

interface SpeechRecognitionEventLike {
  resultIndex: number;
  results: {
    length: number;
    [index: number]: SpeechRecognitionResultLike;
  };
}

interface SpeechRecognitionErrorEventLike {
  error: string;
  message?: string;
}

interface SpeechRecognitionInstanceLike {
  lang: string;
  interimResults: boolean;
  continuous: boolean;
  maxAlternatives: number;
  onresult: ((event: SpeechRecognitionEventLike) => void) | null;
  onerror: ((event: SpeechRecognitionErrorEventLike) => void) | null;
  onend: (() => void) | null;
  start(): void;
  stop(): void;
  abort(): void;
}

type SpeechRecognitionConstructorLike = new () => SpeechRecognitionInstanceLike;

interface VoiceWindow {
  SpeechRecognition?: SpeechRecognitionConstructorLike;
  webkitSpeechRecognition?: SpeechRecognitionConstructorLike;
  MediaRecorder?: typeof MediaRecorder;
}

function getSpeechRecognitionCtor(): SpeechRecognitionConstructorLike | null {
  if (typeof window === "undefined") return null;
  const w = window as unknown as VoiceWindow;
  return w.SpeechRecognition ?? w.webkitSpeechRecognition ?? null;
}

export function isSpeechRecognitionSupported(): boolean {
  return getSpeechRecognitionCtor() !== null;
}

export function isSpeechSynthesisSupported(): boolean {
  return (
    typeof window !== "undefined" &&
    typeof window.speechSynthesis !== "undefined" &&
    typeof SpeechSynthesisUtterance !== "undefined"
  );
}

export function isMediaRecorderSupported(): boolean {
  return (
    typeof window !== "undefined" &&
    typeof (window as unknown as VoiceWindow).MediaRecorder !== "undefined" &&
    typeof navigator !== "undefined" &&
    typeof navigator.mediaDevices?.getUserMedia === "function"
  );
}

export interface VoiceListenerOptions {
  locale?: VoiceLocale;
  interimResults?: boolean;
  /** Keep restarting automatically on browser silence pauses until stop() is called explicitly (Gemini-style). */
  continuous?: boolean;
  onTranscript: (text: string, isFinal: boolean) => void;
  onError?: (errorCode: string) => void;
  onEnd?: () => void;
}

export interface VoiceListenerController {
  start: () => void;
  stop: () => void;
  abort: () => void;
  isListening: () => boolean;
}

export function formatVoiceTimer(totalSeconds: number): string {
  const s = Math.max(0, Math.floor(totalSeconds));
  const mins = Math.floor(s / 60);
  const secs = s % 60;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

export function createVoiceListener(options: VoiceListenerOptions): VoiceListenerController {
  const Ctor = getSpeechRecognitionCtor();
  if (!Ctor) {
    throw new Error("Web Speech Recognition is not supported in this browser.");
  }

  let keepAlive = options.continuous ?? true;
  let shouldKeepListening = false;
  let active = false;
  let disposed = false;
  let restartTimer: number | null = null;
  let accumulatedFinal = "";
  let sessionFinal = "";
  let recognition: SpeechRecognitionInstanceLike | null = null;

  const clearRestart = () => {
    if (restartTimer !== null && typeof window !== "undefined") {
      window.clearTimeout(restartTimer);
      restartTimer = null;
    }
  };

  const spawnInstance = () => {
    const inst = new Ctor();
    inst.lang = options.locale ?? "en-IN";
    inst.interimResults = options.interimResults ?? true;
    inst.continuous = keepAlive;
    inst.maxAlternatives = 1;
    sessionFinal = "";

    inst.onresult = (event: SpeechRecognitionEventLike) => {
      if (disposed) return;
      let finals = "";
      let interim = "";
      for (let i = 0; i < event.results.length; i += 1) {
        const result = event.results[i];
        const chunk = (result[0]?.transcript ?? "").trim();
        if (!chunk) continue;
        if (result.isFinal) {
          finals = finals ? `${finals} ${chunk}` : chunk;
        } else {
          interim = interim ? `${interim} ${chunk}` : chunk;
        }
      }
      sessionFinal = finals;
      const combined = [accumulatedFinal, sessionFinal, interim]
        .filter((part) => part && part.trim())
        .join(" ")
        .replace(/\s+/g, " ")
        .trim();
      if (combined) {
        options.onTranscript(combined, !interim);
      }
    };

    inst.onerror = (event: SpeechRecognitionErrorEventLike) => {
      if (disposed) return;
      const code = event.error || "speech_error";
      // Ignore harmless pause timeouts when continuous mode is active — onend will seamlessly restart
      if (keepAlive && shouldKeepListening && (code === "no-speech" || code === "aborted")) {
        return;
      }
      if (code === "not-allowed" || code === "service-not-allowed" || code === "audio-capture") {
        shouldKeepListening = false;
        active = false;
        clearRestart();
        options.onError?.(code);
        return;
      }
      options.onError?.(code);
    };

    inst.onend = () => {
      if (disposed) return;
      // Preserve finalized words from this browser recognition segment before auto-restarting
      if (sessionFinal) {
        accumulatedFinal = accumulatedFinal
          ? `${accumulatedFinal} ${sessionFinal}`.replace(/\s+/g, " ").trim()
          : sessionFinal;
        sessionFinal = "";
      }
      if (keepAlive && shouldKeepListening) {
        clearRestart();
        restartTimer = window.setTimeout(() => {
          if (!shouldKeepListening) return;
          try {
            spawnInstance();
            recognition?.start();
          } catch {
            // Try once more after short backoff if engine was still winding down
            restartTimer = window.setTimeout(() => {
              if (!shouldKeepListening) return;
              try {
                spawnInstance();
                recognition?.start();
              } catch {
                shouldKeepListening = false;
                active = false;
                options.onEnd?.();
              }
            }, 300);
          }
        }, 120);
        return;
      }
      active = false;
      options.onEnd?.();
    };

    recognition = inst;
  };

  return {
    start: () => {
      disposed = false;
      shouldKeepListening = true;
      active = true;
      accumulatedFinal = "";
      sessionFinal = "";
      clearRestart();
      spawnInstance();
      recognition?.start();
    },
    stop: () => {
      shouldKeepListening = false;
      active = false;
      clearRestart();
      try {
        recognition?.stop();
      } catch {
        // ignore if already stopped
      }
    },
    abort: () => {
      disposed = true;
      shouldKeepListening = false;
      active = false;
      accumulatedFinal = "";
      sessionFinal = "";
      clearRestart();
      if (recognition) {
        recognition.onresult = null;
        recognition.onerror = null;
        recognition.onend = null;
      }
      try {
        recognition?.abort();
      } catch {
        // ignore if already stopped
      }
    },
    isListening: () => active,
  };
}

export interface AudioRecorderController {
  start: () => Promise<void>;
  stop: () => Promise<Blob>;
  cancel: () => void;
  isRecording: () => boolean;
}

export function createAudioRecorder(): AudioRecorderController {
  if (!isMediaRecorderSupported()) {
    throw new Error("MediaRecorder audio capture is not supported in this browser.");
  }

  let stream: MediaStream | null = null;
  let recorder: MediaRecorder | null = null;
  let chunks: BlobPart[] = [];
  let recording = false;

  const cleanupStream = () => {
    if (stream) {
      for (const track of stream.getTracks()) {
        track.stop();
      }
      stream = null;
    }
  };

  const pickMimeType = (): string => {
    const candidates = [
      "audio/webm;codecs=opus",
      "audio/webm",
      "audio/ogg;codecs=opus",
      "audio/mp4",
    ];
    for (const mime of candidates) {
      if (typeof MediaRecorder.isTypeSupported === "function" && MediaRecorder.isTypeSupported(mime)) {
        return mime;
      }
    }
    return "";
  };

  return {
    start: async () => {
      if (recording) return;
      chunks = [];
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mimeType = pickMimeType();
      recorder = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream);
      recorder.ondataavailable = (event: BlobEvent) => {
        if (event.data && event.data.size > 0) {
          chunks.push(event.data);
        }
      };
      recorder.start();
      recording = true;
    },
    stop: () =>
      new Promise<Blob>((resolve, reject) => {
        if (!recorder || !recording) {
          cleanupStream();
          reject(new Error("Audio recorder is not active."));
          return;
        }
        const activeRecorder = recorder;
        activeRecorder.onstop = () => {
          const mimeType = activeRecorder.mimeType || "audio/webm";
          const blob = new Blob(chunks, { type: mimeType });
          chunks = [];
          recorder = null;
          recording = false;
          cleanupStream();
          resolve(blob);
        };
        activeRecorder.onerror = () => {
          chunks = [];
          recorder = null;
          recording = false;
          cleanupStream();
          reject(new Error("Audio recording failed."));
        };
        activeRecorder.stop();
      }),
    cancel: () => {
      if (recorder && recording) {
        recorder.ondataavailable = null;
        recorder.onstop = null;
        recorder.stop();
      }
      chunks = [];
      recorder = null;
      recording = false;
      cleanupStream();
    },
    isRecording: () => recording,
  };
}

export interface TranscribeVoiceOptions {
  apiBaseUrl: string;
  token: string;
  locale?: VoiceLocale;
}

export interface VoiceTranscribeResult {
  transcript: string;
  locale: VoiceLocale;
  provider: string;
}

export async function transcribeVoiceAudio(
  blob: Blob,
  options: TranscribeVoiceOptions,
): Promise<VoiceTranscribeResult> {
  const base = options.apiBaseUrl.replace(/\/+$/, "");
  const form = new FormData();
  const ext = blob.type.includes("ogg")
    ? "ogg"
    : blob.type.includes("mp4")
      ? "mp4"
      : blob.type.includes("wav")
        ? "wav"
        : "webm";
  form.append("audio", blob, `voice.${ext}`);
  form.append("locale", options.locale ?? "en-IN");

  const resp = await fetch(`${base}/api/genie/voice-transcribe`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${options.token}`,
    },
    body: form,
  });

  if (!resp.ok) {
    const detail = await resp.text().catch(() => "");
    throw new Error(detail || `Voice transcription failed (${resp.status}).`);
  }
  return (await resp.json()) as VoiceTranscribeResult;
}

export interface SpeakTextOptions {
  lang?: VoiceLocale;
  rate?: number;
  onEnd?: () => void;
}

export interface SpeakWithGeminiOptions extends SpeakTextOptions {
  apiBaseUrl: string;
  token: string;
  voiceName?: string;
}

let activeGeminiAudio: HTMLAudioElement | null = null;
const geminiTtsUrlCache = new Map<string, string>();
const geminiTtsInflight = new Map<string, Promise<string>>();
let speakGeneration = 0;

// Tiny silent WAV data URI used to unlock autoplay inside a user gesture (mic / send click).
const SILENT_WAV_DATA_URI =
  "data:audio/wav;base64,UklGRigAAABXQVZFZm10IBIAAAABAAEARKwAAIhYAQACABAAAABkYXRhAgAAAAEA";

export function unlockAudioPlayback(): void {
  try {
    const a = new Audio(SILENT_WAV_DATA_URI);
    a.volume = 0;
    void a.play().catch(() => {
      // Ignore autoplay errors in headless/restricted browsers.
    });
  } catch {
    // Ignore
  }
}

export function stopSpeaking(): void {
  speakGeneration += 1;
  if (activeGeminiAudio) {
    try {
      activeGeminiAudio.pause();
      activeGeminiAudio.currentTime = 0;
    } catch {
      // ignore pause errors
    }
    activeGeminiAudio = null;
  }
  if (isSpeechSynthesisSupported()) {
    window.speechSynthesis.cancel();
  }
}

/** Strip markdown, emojis, variation selectors, and INR symbols so neither AI TTS nor fallback ever reads emojis aloud. */
export function cleanTextForSpeech(raw: string): string {
  if (!raw) return "";
  return raw
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
    .replace(/^\s*(?:#{1,6}\s+|[-*•+]\s+|\d+\.\s+)/gm, "")
    .replace(/[`*_~]+/g, "")
    .replace(/₹\s*([0-9][0-9,]*(?:\.[0-9]+)?)/g, (_, amt: string) => `${amt.replace(/,/g, "")} rupees`)
    .replace(/\p{Extended_Pictographic}/gu, " ")
    .replace(/[\u{1F1E0}-\u{1F1FF}\u{FE0E}\u{FE0F}\u{200D}\u{20E3}]/gu, "")
    .replace(/\|/g, ", ")
    .replace(/\s+/g, " ")
    .trim();
}

export function speakText(text: string, options: SpeakTextOptions = {}): void {
  if (!isSpeechSynthesisSupported()) {
    options.onEnd?.();
    return;
  }
  const cleaned = cleanTextForSpeech(text);
  if (!cleaned) {
    options.onEnd?.();
    return;
  }
  window.speechSynthesis.cancel();

  const utterance = new SpeechSynthesisUtterance(cleaned);
  utterance.lang = options.lang ?? "en-IN";
  utterance.rate = options.rate ?? 1.0;

  const voices = window.speechSynthesis.getVoices();
  const matched =
    voices.find((v) => v.lang.toLowerCase() === utterance.lang.toLowerCase()) ??
    voices.find((v) => v.lang.toLowerCase().startsWith(utterance.lang.slice(0, 2).toLowerCase()));
  if (matched) {
    utterance.voice = matched;
  }

  if (options.onEnd) {
    utterance.onend = () => options.onEnd?.();
    utterance.onerror = () => options.onEnd?.();
  }
  window.speechSynthesis.speak(utterance);
}

/**
 * Fetch (with in-memory cache + in-flight deduplication) a Gemini TTS WAV ObjectURL.
 */
async function fetchGeminiTtsUrl(
  cleanedText: string,
  options: SpeakWithGeminiOptions,
): Promise<string> {
  const cacheKey = `${options.voiceName ?? "default"}|${cleanedText}`;
  const cached = geminiTtsUrlCache.get(cacheKey);
  if (cached) return cached;

  const inflight = geminiTtsInflight.get(cacheKey);
  if (inflight) return inflight;

  const promise = (async () => {
    const base = options.apiBaseUrl.replace(/\/+$/, "");
    const payload: Record<string, string> = { text: cleanedText };
    if (options.voiceName) payload.voice_name = options.voiceName;

    const resp = await fetch(`${base}/api/genie/tts`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${options.token}`,
      },
      body: JSON.stringify(payload),
    });
    if (!resp.ok) {
      throw new Error(`TTS HTTP ${resp.status}`);
    }
    const blob = await resp.blob();
    const url = URL.createObjectURL(blob);
    geminiTtsUrlCache.set(cacheKey, url);
    if (geminiTtsUrlCache.size > 40) {
      const oldestKey = geminiTtsUrlCache.keys().next().value;
      if (oldestKey) {
        const oldUrl = geminiTtsUrlCache.get(oldestKey);
        if (oldUrl) URL.revokeObjectURL(oldUrl);
        geminiTtsUrlCache.delete(oldestKey);
      }
    }
    return url;
  })();

  geminiTtsInflight.set(cacheKey, promise);
  try {
    return await promise;
  } finally {
    geminiTtsInflight.delete(cacheKey);
  }
}

function playSingleAudioOrFallback(
  urlPromise: Promise<string>,
  cleanedText: string,
  gen: number,
  options: SpeakWithGeminiOptions,
): Promise<void> {
  return urlPromise
    .then(
      (url) =>
        new Promise<void>((resolve) => {
          if (gen !== speakGeneration) {
            resolve();
            return;
          }
          const audio = new Audio(url);
          activeGeminiAudio = audio;
          audio.onended = () => {
            if (activeGeminiAudio === audio) activeGeminiAudio = null;
            resolve();
          };
          audio.onerror = () => {
            if (activeGeminiAudio === audio) activeGeminiAudio = null;
            if (gen === speakGeneration) {
              speakText(cleanedText, { lang: options.lang, onEnd: () => resolve() });
            } else {
              resolve();
            }
          };
          audio.play().catch(() => {
            if (activeGeminiAudio === audio) activeGeminiAudio = null;
            if (gen === speakGeneration) {
              speakText(cleanedText, { lang: options.lang, onEnd: () => resolve() });
            } else {
              resolve();
            }
          });
        }),
    )
    .catch(
      () =>
        new Promise<void>((resolve) => {
          if (gen === speakGeneration) {
            speakText(cleanedText, { lang: options.lang, onEnd: () => resolve() });
          } else {
            resolve();
          }
        }),
    );
}

/**
 * Play natural human-like speech via server-side Gemini TTS (default: gemini-3.8-flash-lite-tts),
 * caching generated WAV ObjectURLs per text so replays cost ₹0. Falls back to browser speechSynthesis
 * strictly if the API request fails or autoplay is blocked.
 */
export async function speakTextWithGemini(
  text: string,
  options: SpeakWithGeminiOptions,
): Promise<void> {
  const cleaned = cleanTextForSpeech(text).slice(0, 1000);
  if (!cleaned) {
    options.onEnd?.();
    return;
  }

  stopSpeaking();
  const gen = speakGeneration;
  const urlPromise = fetchGeminiTtsUrl(cleaned, options);
  await playSingleAudioOrFallback(urlPromise, cleaned, gen, options);
  if (gen === speakGeneration) {
    options.onEnd?.();
  }
}

export interface StreamingVoiceSpeaker {
  pushRawMarkdown: (fullRawText: string) => void;
  finish: (finalSpokenOrMarkdown: string) => void;
}

const _FIRST_CHUNK_MIN_CHARS = 20;
const _NEXT_CHUNK_MAX_CHARS = 260;

/**
 * Pipelined early-start TTS queue: as soon as the first sentence streams in,
 * immediately starts generating its Gemini TTS audio in parallel while the LLM
 * keeps streaming the rest of the reply. Plays sentence 1 the instant it is
 * ready, then seamlessly plays queued prefetched sentences back-to-back.
 */
export function createStreamingVoiceSpeaker(
  options: SpeakWithGeminiOptions,
): StreamingVoiceSpeaker {
  stopSpeaking();
  const gen = speakGeneration;
  let emittedCharLen = 0;
  let finished = false;
  let playing = false;
  let enqueuedCount = 0;
  const queue: Array<{ text: string; urlPromise: Promise<string> }> = [];

  const drain = async (): Promise<void> => {
    if (playing) return;
    playing = true;
    try {
      while (queue.length > 0 && gen === speakGeneration) {
        const next = queue.shift()!;
        await playSingleAudioOrFallback(next.urlPromise, next.text, gen, options);
      }
    } finally {
      playing = false;
      if (finished && queue.length === 0 && gen === speakGeneration) {
        options.onEnd?.();
      }
    }
  };

  const enqueueChunk = (rawChunk: string): void => {
    const cleaned = rawChunk.trim().slice(0, 1000);
    if (!cleaned || gen !== speakGeneration) return;
    enqueuedCount += 1;
    // Kick off Gemini TTS synthesis immediately in the background!
    const urlPromise = fetchGeminiTtsUrl(cleaned, options);
    // Attach a no-op rejection handler so prefetched errors don't fire unhandledrejection before drain() reads them
    urlPromise.catch(() => {});
    queue.push({ text: cleaned, urlPromise });
    void drain();
  };

  const flushReadySentences = (cleanedFull: string, forceAll: boolean): void => {
    if (gen !== speakGeneration) return;
    let remaining = cleanedFull.slice(emittedCharLen);
    if (!remaining.trim()) return;

    while (remaining.length > 0) {
      // Find first sentence end (. ! ? followed by space or end)
      const minLen = enqueuedCount === 0 ? _FIRST_CHUNK_MIN_CHARS : 40;
      const m = remaining.match(/[.!?](?=\s|$)/);
      if (m && m.index !== undefined && m.index + 1 >= minLen) {
        const splitAt = m.index + 1;
        const piece = remaining.slice(0, splitAt);
        enqueueChunk(piece);
        emittedCharLen += splitAt;
        // Skip whitespace after sentence boundary
        const wsLen = cleanedFull.slice(emittedCharLen).match(/^\s*/)?.[0].length ?? 0;
        emittedCharLen += wsLen;
        remaining = cleanedFull.slice(emittedCharLen);
        continue;
      }

      // Safety cap if LLM emits a very long run-on line without punctuation
      if (remaining.length >= _NEXT_CHUNK_MAX_CHARS) {
        const softBreak = remaining.lastIndexOf(",", _NEXT_CHUNK_MAX_CHARS);
        const spaceBreak = remaining.lastIndexOf(" ", _NEXT_CHUNK_MAX_CHARS);
        const splitAt = softBreak >= minLen ? softBreak + 1 : spaceBreak >= minLen ? spaceBreak : _NEXT_CHUNK_MAX_CHARS;
        enqueueChunk(remaining.slice(0, splitAt));
        emittedCharLen += splitAt;
        const wsLen = cleanedFull.slice(emittedCharLen).match(/^\s*/)?.[0].length ?? 0;
        emittedCharLen += wsLen;
        remaining = cleanedFull.slice(emittedCharLen);
        continue;
      }

      if (forceAll) {
        enqueueChunk(remaining);
        emittedCharLen = cleanedFull.length;
      }
      break;
    }
  };

  return {
    pushRawMarkdown(fullRawText: string): void {
      if (finished || gen !== speakGeneration) return;
      const cleanedFull = cleanTextForSpeech(fullRawText);
      flushReadySentences(cleanedFull, false);
    },
    finish(finalSpokenOrMarkdown: string): void {
      if (finished || gen !== speakGeneration) return;
      finished = true;
      const cleanedFull = cleanTextForSpeech(finalSpokenOrMarkdown);
      // Only flush remaining tail if we already started speaking earlier chunks;
      // otherwise speak the full final text in one shot.
      if (enqueuedCount === 0) {
        if (cleanedFull) {
          enqueueChunk(cleanedFull);
        } else {
          options.onEnd?.();
        }
      } else {
        if (cleanedFull.length > emittedCharLen) {
          flushReadySentences(cleanedFull, true);
        }
        if (!playing && queue.length === 0) {
          options.onEnd?.();
        }
      }
    },
  };
}
