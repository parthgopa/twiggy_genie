import { useEffect, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  HiMiniArrowLeft,
  HiMiniArrowUpTray,
  HiMiniCheck,
  HiMiniClipboardDocument,
  HiMiniMicrophone,
  HiMiniPlay,
  HiMiniSpeakerWave,
  HiMiniSparkles,
  HiMiniStop,
} from 'react-icons/hi2'
import { BrandLogo } from '../components/ui/BrandLogo'
import { Button } from '../components/ui/Button'
import { GENIE_BASE_URL } from '../lib/api'
import {
  isMediaRecorderSupported,
  isSpeechSynthesisSupported,
  speakText,
  stopSpeaking,
  type VoiceLocale,
} from '../lib/voice'

interface TtsModelSpec {
  id: string
  label: string
  tier: string
  note: string
  input_per_1m_usd: number
  output_per_1m_usd: number
  post_2026_input_per_1m_usd: number
  post_2026_output_per_1m_usd: number
  deprecated_path: boolean
}

interface TtsPreviewResult {
  model: string
  label: string
  tier: string
  voice_name: string
  audio_base64: string
  mime_type: string
  source_mime_type: string
  duration_seconds: number
  latency_ms: number
  input_tokens: number
  output_tokens: number
  total_tokens: number
  cost_usd: number
  cost_inr: number
  post_2026_cost_usd: number
  post_2026_cost_inr: number
}

interface SttModelSpec {
  id: string
  label: string
  tier: string
  note: string
  audio_input_per_1m_usd: number
  output_per_1m_usd: number
  is_current_default: boolean
}

interface SttPreviewResult {
  model: string
  label: string
  tier: string
  locale: VoiceLocale
  transcript: string
  latency_ms: number
  input_tokens: number
  output_tokens: number
  total_tokens: number
  cost_usd: number
  cost_inr: number
}

interface ChatModelSpec {
  id: string
  label: string
  tier: string
  note: string
  input_per_1m_usd: number
  output_per_1m_usd: number
  post_2026_input_per_1m_usd: number
  post_2026_output_per_1m_usd: number
  features: string[]
  is_current_default: boolean
}

interface ChatPreviewResult {
  model: string
  label: string
  tier: string
  reply: string
  tool_calls: Array<{ name: string; args: Record<string, unknown> }>
  latency_ms: number
  input_tokens: number
  output_tokens: number
  total_tokens: number
  cost_usd: number
  cost_inr: number
  post_2026_cost_inr: number
}

const CHAT_PRESETS = [
  {
    id: 'tool',
    label: 'Tool-Call Test (Budget + Spice)',
    prompt: 'Find spicy veg biryani in Bengaluru under 350 rupees all-in.',
  },
  {
    id: 'hinglish',
    label: 'Hinglish Test',
    prompt: 'Bhai kuch accha veg khana 300 ke andar batao, peanut allergy hai.',
  },
  {
    id: 'vague',
    label: 'Ask-vs-Act (Vague)',
    prompt: 'Order something nice for me.',
  },
]

const PRESETS = [
  {
    id: 'en',
    label: 'English Sample',
    lang: 'en-IN' as const,
    text: 'Namaste! Your Paneer Butter Masala from Tadka Cafe is confirmed for ₹468. It will arrive hot at your doorstep in about 32 minutes.',
  },
  {
    id: 'hi',
    label: 'Hinglish Sample',
    lang: 'hi-IN' as const,
    text: 'Arre waah! Aapka Paneer Butter Masala Tadka Cafe se confirm ho gaya hai, total ₹468. Bas 32 minute mein garma-garam pahunch jayega!',
  },
]

const FALLBACK_VOICES = ['Kore', 'Puck', 'Aoede', 'Charon', 'Fenrir', 'Zephyr', 'Leda', 'Orus']

const TIER_BADGE_STYLES: Record<string, string> = {
  'Lowest Cost': 'bg-emerald-50 text-emerald-700 border-emerald-200',
  'Fast Lite (3.5)': 'bg-emerald-50 text-emerald-700 border-emerald-200',
  'Lite (3.1)': 'bg-teal-50 text-teal-700 border-teal-200',
  'Best Value': 'bg-amber-50 text-amber-800 border-amber-200',
  'Fastest Lite': 'bg-emerald-50 text-emerald-700 border-emerald-200',
  'Newest Flash': 'bg-violet-50 text-violet-700 border-violet-200',
  'Mid Flash (3.6)': 'bg-sky-50 text-sky-700 border-sky-200',
  'Mid Flash (3.7)': 'bg-sky-50 text-sky-700 border-sky-200',
  'Highest Flash': 'bg-purple-50 text-purple-700 border-purple-200',
  'Fast Flash': 'bg-sky-50 text-sky-700 border-sky-200',
  'Mid Tier (3.5)': 'bg-sky-50 text-sky-700 border-sky-200',
  'Current Default': 'bg-amber-50 text-amber-800 border-amber-200',
  'Legacy Flash': 'bg-stone-100 text-stone-700 border-stone-200',
  'Mid Preview': 'bg-sky-50 text-sky-700 border-sky-200',
  'Highest / Pro': 'bg-purple-50 text-purple-700 border-purple-200',
}

function formatInr(amount: number): string {
  if (amount <= 0) return '₹0.00'
  if (amount < 0.01) return `₹${amount.toFixed(4)}`
  if (amount < 1) return `₹${amount.toFixed(3)}`
  return `₹${amount.toFixed(2)}`
}

export function VoiceLabPage() {
  // ---------------- TTS State ----------------
  const [models, setModels] = useState<TtsModelSpec[]>([])
  const [selectedTtsModel, setSelectedTtsModel] = useState<string>('gemini-3.8-flash-lite-tts')
  const [voices, setVoices] = useState<string[]>(FALLBACK_VOICES)
  const [usdToInr, setUsdToInr] = useState<number>(85)
  const [catalogError, setCatalogError] = useState<string | null>(null)

  const [text, setText] = useState<string>(PRESETS[0].text)
  const [activePreset, setActivePreset] = useState<'en' | 'hi'>('en')
  const [voiceName, setVoiceName] = useState<string>('Kore')

  const [results, setResults] = useState<Record<string, TtsPreviewResult>>({})
  const [loadingMap, setLoadingMap] = useState<Record<string, boolean>>({})
  const [errorMap, setErrorMap] = useState<Record<string, string>>({})
  const [generatingAll, setGeneratingAll] = useState(false)
  const [browserSpeaking, setBrowserSpeaking] = useState(false)
  const [copiedId, setCopiedId] = useState<string | null>(null)

  const urlCacheRef = useRef<Map<string, { url: string; result: TtsPreviewResult }>>(new Map())

  // ---------------- STT State ----------------
  const [sttModels, setSttModels] = useState<SttModelSpec[]>([])
  const [sttLocale, setSttLocale] = useState<VoiceLocale>('en-IN')
  const [sttBlob, setSttBlob] = useState<Blob | null>(null)
  const [sttAudioUrl, setSttAudioUrl] = useState<string | null>(null)
  const [sttRecording, setSttRecording] = useState(false)
  const [sttRecordErr, setSttRecordErr] = useState<string | null>(null)
  const [sttResults, setSttResults] = useState<Record<string, SttPreviewResult>>({})
  const [sttLoadingMap, setSttLoadingMap] = useState<Record<string, boolean>>({})
  const [sttErrorMap, setSttErrorMap] = useState<Record<string, string>>({})
  const [sttRunningAll, setSttRunningAll] = useState(false)
  const [sttCopiedId, setSttCopiedId] = useState<string | null>(null)

  // ---------------- Chat LLM State ----------------
  const [chatModels, setChatModels] = useState<ChatModelSpec[]>([])
  const [chatPrompt, setChatPrompt] = useState<string>(CHAT_PRESETS[0].prompt)
  const [activeChatPreset, setActiveChatPreset] = useState<string>(CHAT_PRESETS[0].id)
  const [chatResults, setChatResults] = useState<Record<string, ChatPreviewResult>>({})
  const [chatLoadingMap, setChatLoadingMap] = useState<Record<string, boolean>>({})
  const [chatErrorMap, setChatErrorMap] = useState<Record<string, string>>({})
  const [chatRunningAll, setChatRunningAll] = useState(false)
  const [chatCopiedId, setChatCopiedId] = useState<string | null>(null)

  const mediaRecorderRef = useRef<MediaRecorder | null>(null)
  const mediaStreamRef = useRef<MediaStream | null>(null)
  const chunksRef = useRef<BlobPart[]>([])
  const fileInputRef = useRef<HTMLInputElement | null>(null)

  useEffect(() => {
    let cancelled = false
    async function loadCatalogs() {
      try {
        const [ttsResp, sttResp, chatResp] = await Promise.all([
          fetch(`${GENIE_BASE_URL}/api/genie/tts-models`),
          fetch(`${GENIE_BASE_URL}/api/genie/stt-models`),
          fetch(`${GENIE_BASE_URL}/api/genie/chat-models`),
        ])
        if (ttsResp.ok) {
          const data = await ttsResp.json()
          if (!cancelled) {
            setModels(Array.isArray(data.models) ? data.models : [])
            if (typeof data.selected_model === 'string') setSelectedTtsModel(data.selected_model)
            if (Array.isArray(data.voices) && data.voices.length > 0) setVoices(data.voices)
            if (typeof data.usd_to_inr === 'number') setUsdToInr(data.usd_to_inr)
          }
        } else {
          throw new Error(`TTS HTTP ${ttsResp.status}`)
        }
        if (sttResp.ok) {
          const sdata = await sttResp.json()
          if (!cancelled) {
            setSttModels(Array.isArray(sdata.models) ? sdata.models : [])
          }
        }
        if (chatResp.ok) {
          const cdata = await chatResp.json()
          if (!cancelled) {
            setChatModels(Array.isArray(cdata.models) ? cdata.models : [])
          }
        }
      } catch (err) {
        if (!cancelled) {
          setCatalogError(
            `Could not load voice model catalogs from ${GENIE_BASE_URL} (${
              err instanceof Error ? err.message : 'network error'
            }).`,
          )
        }
      }
    }
    loadCatalogs()
    const cache = urlCacheRef.current
    return () => {
      cancelled = true
      stopSpeaking()
      mediaRecorderRef.current?.stop()
      mediaStreamRef.current?.getTracks().forEach((t) => t.stop())
      for (const entry of cache.values()) {
        URL.revokeObjectURL(entry.url)
      }
      cache.clear()
    }
  }, [])

  useEffect(() => {
    return () => {
      if (sttAudioUrl) URL.revokeObjectURL(sttAudioUrl)
    }
  }, [sttAudioUrl])

  // ---------------- TTS Handlers ----------------
  const trimmedText = text.trim()

  const audioUrlFor = (modelId: string): string | null => {
    const key = `${modelId}|${voiceName}|${trimmedText}`
    return urlCacheRef.current.get(key)?.url ?? null
  }

  const resultFor = (modelId: string): TtsPreviewResult | null => {
    const key = `${modelId}|${voiceName}|${trimmedText}`
    return urlCacheRef.current.get(key)?.result ?? results[key] ?? null
  }

  const synthesizeOne = async (modelId: string) => {
    if (!trimmedText) return
    const cacheKey = `${modelId}|${voiceName}|${trimmedText}`
    const cached = urlCacheRef.current.get(cacheKey)
    if (cached) {
      setResults((prev) => ({ ...prev, [cacheKey]: cached.result }))
      return
    }

    setLoadingMap((prev) => ({ ...prev, [modelId]: true }))
    setErrorMap((prev) => ({ ...prev, [modelId]: '' }))

    try {
      const resp = await fetch(`${GENIE_BASE_URL}/api/genie/tts-preview`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ model: modelId, text: trimmedText, voice_name: voiceName }),
      })
      if (!resp.ok) {
        const errText = await resp.text().catch(() => '')
        let detail = `HTTP ${resp.status}`
        try {
          detail = JSON.parse(errText).detail || detail
        } catch {
          if (errText) detail = errText.slice(0, 160)
        }
        throw new Error(detail)
      }

      const data = (await resp.json()) as TtsPreviewResult
      const binStr = atob(data.audio_base64)
      const bytes = new Uint8Array(binStr.length)
      for (let i = 0; i < binStr.length; i++) bytes[i] = binStr.charCodeAt(i)
      const url = URL.createObjectURL(new Blob([bytes], { type: data.mime_type || 'audio/wav' }))

      urlCacheRef.current.set(cacheKey, { url, result: data })
      setResults((prev) => ({ ...prev, [cacheKey]: data }))
    } catch (err) {
      setErrorMap((prev) => ({
        ...prev,
        [modelId]: err instanceof Error ? err.message : 'TTS generation failed',
      }))
    } finally {
      setLoadingMap((prev) => ({ ...prev, [modelId]: false }))
    }
  }

  const handleGenerateAll = async () => {
    if (!trimmedText || models.length === 0) return
    setGeneratingAll(true)
    try {
      await Promise.all(models.map((m) => synthesizeOne(m.id)))
    } finally {
      setGeneratingAll(false)
    }
  }

  const handleBrowserSpeak = () => {
    if (browserSpeaking) {
      stopSpeaking()
      setBrowserSpeaking(false)
      return
    }
    setBrowserSpeaking(true)
    speakText(trimmedText, {
      lang: activePreset === 'hi' ? 'hi-IN' : 'en-IN',
      onEnd: () => setBrowserSpeaking(false),
    })
  }

  const handleCopyWinner = async (modelId: string) => {
    try {
      await navigator.clipboard.writeText(`model="${modelId}" voice_name="${voiceName}"`)
      setCopiedId(modelId)
      window.setTimeout(() => setCopiedId((prev) => (prev === modelId ? null : prev)), 2000)
    } catch {
      // ignore clipboard errors
    }
  }

  // ---------------- STT Handlers ----------------
  const setNewSttClip = (blob: Blob) => {
    setSttBlob(blob)
    setSttAudioUrl((prev) => {
      if (prev) URL.revokeObjectURL(prev)
      return URL.createObjectURL(blob)
    })
    setSttResults({})
    setSttErrorMap({})
    setSttRecordErr(null)
  }

  const toggleRecording = async () => {
    if (sttRecording) {
      mediaRecorderRef.current?.stop()
      setSttRecording(false)
      return
    }
    if (!isMediaRecorderSupported()) {
      setSttRecordErr('Microphone recording is not supported in this browser. Try uploading an audio file instead.')
      return
    }
    setSttRecordErr(null)
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      mediaStreamRef.current = stream
      const mimeType = MediaRecorder.isTypeSupported('audio/webm;codecs=opus')
        ? 'audio/webm;codecs=opus'
        : MediaRecorder.isTypeSupported('audio/webm')
          ? 'audio/webm'
          : ''
      const recorder = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream)
      chunksRef.current = []
      recorder.ondataavailable = (ev) => {
        if (ev.data && ev.data.size > 0) chunksRef.current.push(ev.data)
      }
      recorder.onstop = () => {
        const blob = new Blob(chunksRef.current, { type: recorder.mimeType || 'audio/webm' })
        stream.getTracks().forEach((t) => t.stop())
        mediaStreamRef.current = null
        if (blob.size > 0) setNewSttClip(blob)
      }
      mediaRecorderRef.current = recorder
      recorder.start()
      setSttRecording(true)
    } catch (err) {
      setSttRecordErr(
        `Microphone access failed: ${err instanceof Error ? err.message : 'permission denied'}.`,
      )
    }
  }

  const handleFileUpload = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (!file) return
    if (file.size > 5 * 1024 * 1024) {
      setSttRecordErr('Audio file must be 5 MB or smaller.')
      return
    }
    setNewSttClip(file)
  }

  const transcribeOne = async (modelId: string) => {
    if (!sttBlob) return
    setSttLoadingMap((prev) => ({ ...prev, [modelId]: true }))
    setSttErrorMap((prev) => ({ ...prev, [modelId]: '' }))

    try {
      const ext = sttBlob.type.includes('ogg')
        ? 'ogg'
        : sttBlob.type.includes('mp4')
          ? 'mp4'
          : sttBlob.type.includes('wav')
            ? 'wav'
            : sttBlob.type.includes('mpeg') || sttBlob.type.includes('mp3')
              ? 'mp3'
              : 'webm'
      const form = new FormData()
      form.append('audio', sttBlob, `sample.${ext}`)
      form.append('model', modelId)
      form.append('locale', sttLocale)

      const resp = await fetch(`${GENIE_BASE_URL}/api/genie/stt-preview`, {
        method: 'POST',
        body: form,
      })
      if (!resp.ok) {
        const errText = await resp.text().catch(() => '')
        let detail = `HTTP ${resp.status}`
        try {
          detail = JSON.parse(errText).detail || detail
        } catch {
          if (errText) detail = errText.slice(0, 160)
        }
        throw new Error(detail)
      }
      const data = (await resp.json()) as SttPreviewResult
      setSttResults((prev) => ({ ...prev, [modelId]: data }))
    } catch (err) {
      setSttErrorMap((prev) => ({
        ...prev,
        [modelId]: err instanceof Error ? err.message : 'STT transcription failed',
      }))
    } finally {
      setSttLoadingMap((prev) => ({ ...prev, [modelId]: false }))
    }
  }

  const handleTranscribeAll = async () => {
    if (!sttBlob || sttModels.length === 0) return
    setSttRunningAll(true)
    try {
      await Promise.all(sttModels.map((m) => transcribeOne(m.id)))
    } finally {
      setSttRunningAll(false)
    }
  }

  const handleCopySttWinner = async (modelId: string) => {
    try {
      await navigator.clipboard.writeText(`stt_model="${modelId}" locale="${sttLocale}"`)
      setSttCopiedId(modelId)
      window.setTimeout(() => setSttCopiedId((prev) => (prev === modelId ? null : prev)), 2000)
    } catch {
      // ignore clipboard errors
    }
  }

  // ---------------- Chat LLM Handlers ----------------
  const runChatOne = async (modelId: string) => {
    const trimmed = chatPrompt.trim()
    if (!trimmed) return
    setChatLoadingMap((prev) => ({ ...prev, [modelId]: true }))
    setChatErrorMap((prev) => ({ ...prev, [modelId]: '' }))
    try {
      const resp = await fetch(`${GENIE_BASE_URL}/api/genie/chat-preview`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ model: modelId, prompt: trimmed }),
      })
      if (!resp.ok) {
        const errText = await resp.text().catch(() => '')
        let detail = `HTTP ${resp.status}`
        try {
          detail = JSON.parse(errText).detail || detail
        } catch {
          if (errText) detail = errText.slice(0, 160)
        }
        throw new Error(detail)
      }
      const data = (await resp.json()) as ChatPreviewResult
      setChatResults((prev) => ({ ...prev, [modelId]: data }))
    } catch (err) {
      setChatErrorMap((prev) => ({
        ...prev,
        [modelId]: err instanceof Error ? err.message : 'Chat test failed',
      }))
    } finally {
      setChatLoadingMap((prev) => ({ ...prev, [modelId]: false }))
    }
  }

  const handleRunAllChat = async () => {
    if (!chatPrompt.trim() || chatModels.length === 0) return
    setChatRunningAll(true)
    try {
      await Promise.all(chatModels.map((m) => runChatOne(m.id)))
    } finally {
      setChatRunningAll(false)
    }
  }

  const handleCopyChatWinner = async (modelId: string) => {
    try {
      await navigator.clipboard.writeText(`GENIE_MODEL="${modelId}"`)
      setChatCopiedId(modelId)
      window.setTimeout(() => setChatCopiedId((prev) => (prev === modelId ? null : prev)), 2000)
    } catch {
      // ignore clipboard errors
    }
  }

  const summaryRows = useMemo(
    () => models.map((m) => ({ spec: m, res: resultFor(m.id) })),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [models, results, voiceName, trimmedText],
  )

  return (
    <div className="min-h-screen bg-surface pb-16">
      <header className="sticky top-0 z-20 border-b border-border bg-surface/95 backdrop-blur">
        <div className="mx-auto flex max-w-6xl items-center justify-between px-4 py-3.5 sm:px-6">
          <div className="flex items-center gap-3">
            <BrandLogo />
            <span className="hidden rounded-full border border-border bg-surface-oat px-2.5 py-0.5 text-[11px] font-semibold text-on-surface-muted sm:inline-block">
              Voice Lab · Gemini TTS &amp; STT Comparator
            </span>
          </div>
          <Link
            to="/genie"
            className="inline-flex items-center gap-1.5 rounded-full border border-border bg-white px-3.5 py-1.5 text-[13px] font-medium text-on-surface transition hover:bg-surface-oat"
          >
            <HiMiniArrowLeft className="h-4 w-4" />
            Back to Genie
          </Link>
        </div>
      </header>

      <main className="mx-auto max-w-6xl px-4 pt-8 sm:px-6">
        {/* ================= SECTION 1: TTS ================= */}
        <div className="mb-6">
          <h1 className="text-2xl font-bold tracking-tight text-on-surface sm:text-3xl">
            1. Text-to-Speech (TTS) Comparator — Low → High
          </h1>
          <p className="mt-1.5 text-sm text-on-surface-muted">
            Genie is now wired to{' '}
            <code className="rounded bg-emerald-50 px-1.5 py-0.5 text-xs font-semibold text-emerald-700">
              {selectedTtsModel}
            </code>{' '}
            for human-like replies (with automatic browser fallback). Use this lab to compare all 5 live Gemini TTS models (1 USD = ₹{usdToInr}).
          </p>
        </div>

        <section className="mb-8 rounded-2xl border border-border bg-white p-5 shadow-xs">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              {PRESETS.map((p) => (
                <button
                  key={p.id}
                  type="button"
                  onClick={() => {
                    setActivePreset(p.id as 'en' | 'hi')
                    setText(p.text)
                  }}
                  className={`rounded-full border px-3 py-1 text-xs font-semibold transition ${
                    activePreset === p.id
                      ? 'border-primary bg-primary text-white'
                      : 'border-border bg-surface text-on-surface hover:bg-surface-oat'
                  }`}
                >
                  {p.label}
                </button>
              ))}
            </div>

            <label className="flex items-center gap-2 text-xs font-medium text-on-surface-muted">
              Voice:
              <select
                value={voiceName}
                onChange={(e) => setVoiceName(e.target.value)}
                className="rounded-lg border border-border bg-surface px-2.5 py-1.5 text-xs font-semibold text-on-surface focus:border-primary focus:outline-none"
              >
                {voices.map((v) => (
                  <option key={v} value={v}>
                    {v}
                  </option>
                ))}
              </select>
            </label>
          </div>

          <textarea
            value={text}
            maxLength={320}
            rows={2}
            onChange={(e) => setText(e.target.value)}
            placeholder="Enter up to 320 characters to test all Gemini TTS voices…"
            className="w-full resize-none rounded-xl border border-border bg-surface px-3.5 py-2.5 text-sm text-on-surface focus:border-primary focus:outline-none"
          />

          <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
            <span className="text-xs text-on-surface-muted">
              {text.length} / 320 chars · Cached per (model, voice, text) so replays cost ₹0
            </span>
            <Button
              type="button"
              onClick={handleGenerateAll}
              disabled={!trimmedText || generatingAll || models.length === 0}
              className="inline-flex items-center gap-2"
            >
              <HiMiniSparkles className="h-4 w-4" />
              {generatingAll ? 'Generating all 5 voices…' : 'Generate All 5 Voices'}
            </Button>
          </div>
        </section>

        {catalogError && (
          <div className="mb-6 rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-700">
            {catalogError}
          </div>
        )}

        <section className="grid gap-4 md:grid-cols-2">
          <article className="flex flex-col justify-between rounded-2xl border border-dashed border-stone-300 bg-surface-oat/60 p-5">
            <div>
              <div className="flex items-start justify-between gap-2">
                <div>
                  <span className="inline-block rounded-full border border-stone-300 bg-white px-2.5 py-0.5 text-[11px] font-semibold text-stone-600">
                    Old Fallback Baseline
                  </span>
                  <h2 className="mt-2 text-base font-bold text-on-surface">
                    Browser <code className="text-sm">window.speechSynthesis</code>
                  </h2>
                  <p className="mt-1 text-xs text-on-surface-muted">
                    No AI model — kept strictly as a fallback if Gemini TTS is offline.
                  </p>
                </div>
                <div className="text-right">
                  <div className="text-lg font-bold text-on-surface">₹0.00</div>
                  <div className="text-[11px] text-on-surface-muted">0 tokens</div>
                </div>
              </div>
            </div>

            <div className="mt-4 flex items-center justify-between">
              <button
                type="button"
                disabled={!isSpeechSynthesisSupported() || !trimmedText}
                onClick={handleBrowserSpeak}
                className="inline-flex items-center gap-2 rounded-xl border border-border bg-white px-4 py-2 text-xs font-semibold text-on-surface transition hover:bg-stone-100 disabled:opacity-50"
              >
                {browserSpeaking ? <HiMiniStop className="h-4 w-4 text-red-600" /> : <HiMiniPlay className="h-4 w-4" />}
                {browserSpeaking ? 'Stop Baseline' : 'Play Old Robotic Voice'}
              </button>
              <span className="text-[11px] text-on-surface-muted">Instant · Zero API cost</span>
            </div>
          </article>

          {models.map((m) => {
            const res = resultFor(m.id)
            const url = audioUrlFor(m.id)
            const loading = Boolean(loadingMap[m.id])
            const err = errorMap[m.id]
            const isSelected = m.id === selectedTtsModel
            const badgeClass = TIER_BADGE_STYLES[m.tier] || 'bg-stone-100 text-stone-700 border-stone-200'

            return (
              <article
                key={m.id}
                className={`flex flex-col justify-between rounded-2xl border bg-white p-5 shadow-xs transition ${
                  isSelected ? 'border-emerald-400 ring-1 ring-emerald-200' : 'border-border hover:border-primary/40'
                }`}
              >
                <div>
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className={`inline-block rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${badgeClass}`}>
                          {m.tier}
                        </span>
                        {isSelected && (
                          <span className="rounded-full border border-emerald-300 bg-emerald-50 px-2 py-0.5 text-[10px] font-bold text-emerald-700">
                            Active in Genie ✓
                          </span>
                        )}
                        {m.deprecated_path && (
                          <span className="rounded-full border border-orange-200 bg-orange-50 px-2 py-0.5 text-[10px] font-semibold text-orange-700">
                            Legacy Preview
                          </span>
                        )}
                      </div>
                      <h2 className="mt-2 text-base font-bold text-on-surface">{m.label}</h2>
                      <p className="text-[11px] font-mono text-on-surface-muted">{m.id}</p>
                    </div>
                    <div className="text-right">
                      <div className="text-lg font-bold text-on-surface">
                        {res ? formatInr(res.cost_inr) : '—'}
                      </div>
                      <div className="text-[11px] text-on-surface-muted">
                        {res ? `per clip ($${res.cost_usd.toFixed(6)})` : `$${m.output_per_1m_usd}/1M out`}
                      </div>
                    </div>
                  </div>

                  <p className="mt-2 text-xs text-on-surface-muted">{m.note}</p>

                  {res && (
                    <div className="mt-3 grid grid-cols-4 gap-2 rounded-xl bg-surface p-2.5 text-center">
                      <div>
                        <div className="text-[10px] font-medium uppercase text-on-surface-muted">In Tok</div>
                        <div className="text-xs font-bold text-on-surface">{res.input_tokens}</div>
                      </div>
                      <div>
                        <div className="text-[10px] font-medium uppercase text-on-surface-muted">Out Tok</div>
                        <div className="text-xs font-bold text-on-surface">{res.output_tokens}</div>
                      </div>
                      <div>
                        <div className="text-[10px] font-medium uppercase text-on-surface-muted">Audio</div>
                        <div className="text-xs font-bold text-on-surface">{res.duration_seconds}s</div>
                      </div>
                      <div>
                        <div className="text-[10px] font-medium uppercase text-on-surface-muted">Latency</div>
                        <div className="text-xs font-bold text-on-surface">{(res.latency_ms / 1000).toFixed(2)}s</div>
                      </div>
                    </div>
                  )}

                  {res && res.post_2026_cost_inr > res.cost_inr && (
                    <p className="mt-2 text-[11px] text-amber-700">
                      From Jan 1, 2027 (post-intro): <strong>{formatInr(res.post_2026_cost_inr)}</strong> / clip
                    </p>
                  )}

                  {err && (
                    <p className="mt-2 rounded-lg border border-red-200 bg-red-50 px-2.5 py-1.5 text-xs text-red-700">
                      {err}
                    </p>
                  )}
                </div>

                <div className="mt-4 flex flex-col gap-2.5">
                  {url && <audio controls src={url} className="h-9 w-full" preload="auto" />}
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <button
                      type="button"
                      disabled={loading || !trimmedText}
                      onClick={() => synthesizeOne(m.id)}
                      className="inline-flex items-center gap-1.5 rounded-xl bg-primary px-3.5 py-2 text-xs font-semibold text-white transition hover:bg-primary/90 disabled:opacity-50"
                    >
                      <HiMiniSpeakerWave className="h-4 w-4" />
                      {loading ? 'Generating…' : url ? 'Cached ✓ (Ready)' : 'Generate Voice'}
                    </button>

                    <button
                      type="button"
                      onClick={() => handleCopyWinner(m.id)}
                      className="inline-flex items-center gap-1 rounded-xl border border-border bg-white px-3 py-2 text-xs font-semibold text-on-surface transition hover:bg-surface-oat"
                    >
                      {copiedId === m.id ? (
                        <>
                          <HiMiniCheck className="h-3.5 w-3.5 text-emerald-600" />
                          Copied!
                        </>
                      ) : (
                        <>
                          <HiMiniClipboardDocument className="h-3.5 w-3.5" />
                          Copy Winner
                        </>
                      )}
                    </button>
                  </div>
                </div>
              </article>
            )
          })}
        </section>

        {/* TTS Cost Projection Table */}
        <section className="mt-8 overflow-hidden rounded-2xl border border-border bg-white shadow-xs">
          <div className="border-b border-border px-5 py-3.5">
            <h3 className="text-sm font-bold text-on-surface">
              TTS Cost Comparison — 100 &amp; 1,000 Spoken Genie Replies (INR)
            </h3>
            <p className="text-xs text-on-surface-muted">
              Calculated from actual API token counts returned on your current sentence (1 USD = ₹{usdToInr}).
            </p>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-surface text-[11px] uppercase tracking-wide text-on-surface-muted">
                <tr>
                  <th className="px-4 py-2.5">Model</th>
                  <th className="px-4 py-2.5">Rate (In / Out per 1M)</th>
                  <th className="px-4 py-2.5 text-right">Tokens</th>
                  <th className="px-4 py-2.5 text-right">1 Clip</th>
                  <th className="px-4 py-2.5 text-right">100 Replies</th>
                  <th className="px-4 py-2.5 text-right">1,000 Replies</th>
                  <th className="px-4 py-2.5 text-right">Post-2026 (1k)</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {summaryRows.map(({ spec, res }) => (
                  <tr key={spec.id} className="hover:bg-surface/60">
                    <td className="px-4 py-2.5 font-semibold text-on-surface">{spec.label}</td>
                    <td className="px-4 py-2.5 font-mono text-on-surface-muted">
                      ${spec.input_per_1m_usd.toFixed(2)} / ${spec.output_per_1m_usd.toFixed(2)}
                    </td>
                    <td className="px-4 py-2.5 text-right font-mono">
                      {res ? `${res.input_tokens} / ${res.output_tokens}` : '—'}
                    </td>
                    <td className="px-4 py-2.5 text-right font-semibold">{res ? formatInr(res.cost_inr) : '—'}</td>
                    <td className="px-4 py-2.5 text-right font-semibold">{res ? formatInr(res.cost_inr * 100) : '—'}</td>
                    <td className="px-4 py-2.5 text-right font-semibold text-primary">
                      {res ? formatInr(res.cost_inr * 1000) : '—'}
                    </td>
                    <td className="px-4 py-2.5 text-right text-on-surface-muted">
                      {res ? formatInr(res.post_2026_cost_inr * 1000) : '—'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        {/* ================= SECTION 2: STT COMPARATOR ================= */}
        <div className="mb-6 mt-14 border-t border-border pt-10">
          <h2 className="text-2xl font-bold tracking-tight text-on-surface sm:text-3xl">
            2. Speech-to-Text (STT) Comparator — Low → High
          </h2>
          <p className="mt-1.5 text-sm text-on-surface-muted">
            Record once with your mic (or upload a short clip ≤ 5 MB) and transcribe it across all 6 accessible Google Gemini audio-input models side-by-side to compare accuracy, latency, token usage, and exact ₹ cost.
          </p>
        </div>

        <section className="mb-8 rounded-2xl border border-border bg-white p-5 shadow-xs">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2.5">
              <button
                type="button"
                onClick={toggleRecording}
                className={`inline-flex items-center gap-2 rounded-xl px-4 py-2.5 text-xs font-semibold transition ${
                  sttRecording
                    ? 'bg-red-600 text-white hover:bg-red-700'
                    : 'bg-primary text-white hover:bg-primary/90'
                }`}
              >
                {sttRecording ? <HiMiniStop className="h-4 w-4" /> : <HiMiniMicrophone className="h-4 w-4" />}
                {sttRecording ? 'Stop Recording' : 'Record Voice Sample'}
              </button>

              <input
                ref={fileInputRef}
                type="file"
                accept="audio/*"
                onChange={handleFileUpload}
                className="hidden"
              />
              <button
                type="button"
                onClick={() => {
                  if (sttRecording) {
                    if (mediaRecorderRef.current) {
                      mediaRecorderRef.current.onstop = null
                      try {
                        mediaRecorderRef.current.stop()
                      } catch {
                        // ignore stop errors
                      }
                      mediaRecorderRef.current = null
                    }
                    mediaStreamRef.current?.getTracks().forEach((t) => t.stop())
                    mediaStreamRef.current = null
                    chunksRef.current = []
                    setSttRecording(false)
                  }
                  fileInputRef.current?.click()
                }}
                className="inline-flex items-center gap-1.5 rounded-xl border border-border bg-surface px-3.5 py-2.5 text-xs font-semibold text-on-surface transition hover:bg-surface-oat"
              >
                <HiMiniArrowUpTray className="h-4 w-4" />
                Upload Audio
              </button>
            </div>

            <div className="flex items-center gap-2">
              {(['en-IN', 'hi-IN'] as const).map((loc) => (
                <button
                  key={loc}
                  type="button"
                  onClick={() => setSttLocale(loc)}
                  className={`rounded-full border px-3 py-1 text-xs font-semibold transition ${
                    sttLocale === loc
                      ? 'border-primary bg-primary text-white'
                      : 'border-border bg-surface text-on-surface hover:bg-surface-oat'
                  }`}
                >
                  {loc === 'en-IN' ? 'English (en-IN)' : 'Hindi / Hinglish (hi-IN)'}
                </button>
              ))}
            </div>
          </div>

          {sttRecordErr && (
            <p className="mt-3 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700">
              {sttRecordErr}
            </p>
          )}

          {sttAudioUrl && sttBlob && (
            <div className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-border bg-surface p-3">
              <div className="flex min-w-0 flex-1 items-center gap-3">
                <audio controls src={sttAudioUrl} className="h-9 w-full max-w-md" />
                <span className="shrink-0 text-[11px] font-medium text-on-surface-muted">
                  {(sttBlob.size / 1024).toFixed(1)} KB
                </span>
              </div>
              <Button
                type="button"
                onClick={handleTranscribeAll}
                disabled={sttRunningAll || sttModels.length === 0}
                className="inline-flex items-center gap-2"
              >
                <HiMiniSparkles className="h-4 w-4" />
                {sttRunningAll ? 'Transcribing all 6…' : 'Transcribe on All 6 Models'}
              </Button>
            </div>
          )}
        </section>

        <section className="grid gap-4 md:grid-cols-2">
          {sttModels.map((m) => {
            const res = sttResults[m.id]
            const loading = Boolean(sttLoadingMap[m.id])
            const err = sttErrorMap[m.id]
            const badgeClass = TIER_BADGE_STYLES[m.tier] || 'bg-stone-100 text-stone-700 border-stone-200'

            return (
              <article
                key={m.id}
                className={`flex flex-col justify-between rounded-2xl border bg-white p-5 shadow-xs transition ${
                  m.is_current_default ? 'border-amber-300 ring-1 ring-amber-100' : 'border-border hover:border-primary/40'
                }`}
              >
                <div>
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className={`inline-block rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${badgeClass}`}>
                          {m.tier}
                        </span>
                      </div>
                      <h3 className="mt-2 text-base font-bold text-on-surface">{m.label}</h3>
                      <p className="text-[11px] font-mono text-on-surface-muted">{m.id}</p>
                    </div>
                    <div className="text-right">
                      <div className="text-lg font-bold text-on-surface">
                        {res ? formatInr(res.cost_inr) : '—'}
                      </div>
                      <div className="text-[11px] text-on-surface-muted">
                        {res ? `per clip ($${res.cost_usd.toFixed(6)})` : `$${m.audio_input_per_1m_usd}/1M audio in`}
                      </div>
                    </div>
                  </div>

                  <p className="mt-2 text-xs text-on-surface-muted">{m.note}</p>

                  {res && (
                    <>
                      <div className="mt-3 rounded-xl border border-border bg-surface p-3 text-sm font-medium text-on-surface">
                        “{res.transcript || '(empty transcript)'}”
                      </div>
                      <div className="mt-2.5 grid grid-cols-3 gap-2 rounded-xl bg-surface-oat/70 p-2 text-center">
                        <div>
                          <div className="text-[10px] font-medium uppercase text-on-surface-muted">In Tok</div>
                          <div className="text-xs font-bold text-on-surface">{res.input_tokens}</div>
                        </div>
                        <div>
                          <div className="text-[10px] font-medium uppercase text-on-surface-muted">Out Tok</div>
                          <div className="text-xs font-bold text-on-surface">{res.output_tokens}</div>
                        </div>
                        <div>
                          <div className="text-[10px] font-medium uppercase text-on-surface-muted">Latency</div>
                          <div className="text-xs font-bold text-on-surface">{(res.latency_ms / 1000).toFixed(2)}s</div>
                        </div>
                      </div>
                    </>
                  )}

                  {err && (
                    <p className="mt-2 rounded-lg border border-red-200 bg-red-50 px-2.5 py-1.5 text-xs text-red-700">
                      {err}
                    </p>
                  )}
                </div>

                <div className="mt-4 flex flex-wrap items-center justify-between gap-2">
                  <button
                    type="button"
                    disabled={loading || !sttBlob}
                    onClick={() => transcribeOne(m.id)}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-primary px-3.5 py-2 text-xs font-semibold text-white transition hover:bg-primary/90 disabled:opacity-50"
                  >
                    <HiMiniMicrophone className="h-4 w-4" />
                    {loading ? 'Transcribing…' : res ? 'Re-run' : 'Transcribe'}
                  </button>
                  <button
                    type="button"
                    onClick={() => handleCopySttWinner(m.id)}
                    className="inline-flex items-center gap-1 rounded-xl border border-border bg-white px-3 py-2 text-xs font-semibold text-on-surface transition hover:bg-surface-oat"
                  >
                    {sttCopiedId === m.id ? (
                      <>
                        <HiMiniCheck className="h-3.5 w-3.5 text-emerald-600" />
                        Copied!
                      </>
                    ) : (
                      <>
                        <HiMiniClipboardDocument className="h-3.5 w-3.5" />
                        Copy Winner
                      </>
                    )}
                  </button>
                </div>
              </article>
            )
          })}
        </section>

        {/* STT Cost Projection Table */}
        <section className="mt-8 overflow-hidden rounded-2xl border border-border bg-white shadow-xs">
          <div className="border-b border-border px-5 py-3.5">
            <h3 className="text-sm font-bold text-on-surface">
              STT Cost Comparison — 100 &amp; 1,000 Voice Commands (INR)
            </h3>
            <p className="text-xs text-on-surface-muted">
              Calculated from actual API audio-input &amp; transcript tokens returned on your recorded clip (1 USD = ₹{usdToInr}).
            </p>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-surface text-[11px] uppercase tracking-wide text-on-surface-muted">
                <tr>
                  <th className="px-4 py-2.5">Model</th>
                  <th className="px-4 py-2.5">Rate (Audio In / Out per 1M)</th>
                  <th className="px-4 py-2.5 text-right">Tokens</th>
                  <th className="px-4 py-2.5 text-right">Latency</th>
                  <th className="px-4 py-2.5 text-right">1 Clip</th>
                  <th className="px-4 py-2.5 text-right">100 Clips</th>
                  <th className="px-4 py-2.5 text-right">1,000 Clips</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {sttModels.map((m) => {
                  const res = sttResults[m.id]
                  return (
                    <tr key={m.id} className="hover:bg-surface/60">
                      <td className="px-4 py-2.5 font-semibold text-on-surface">{m.label}</td>
                      <td className="px-4 py-2.5 font-mono text-on-surface-muted">
                        ${m.audio_input_per_1m_usd.toFixed(2)} / ${m.output_per_1m_usd.toFixed(2)}
                      </td>
                      <td className="px-4 py-2.5 text-right font-mono">
                        {res ? `${res.input_tokens} / ${res.output_tokens}` : '—'}
                      </td>
                      <td className="px-4 py-2.5 text-right">
                        {res ? `${(res.latency_ms / 1000).toFixed(2)}s` : '—'}
                      </td>
                      <td className="px-4 py-2.5 text-right font-semibold">{res ? formatInr(res.cost_inr) : '—'}</td>
                      <td className="px-4 py-2.5 text-right font-semibold">{res ? formatInr(res.cost_inr * 100) : '—'}</td>
                      <td className="px-4 py-2.5 text-right font-semibold text-primary">
                        {res ? formatInr(res.cost_inr * 1000) : '—'}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </section>

        {/* ================= SECTION 3: CHAT LLM COMPARATOR ================= */}
        <div className="mb-6 mt-14 border-t border-border pt-10">
          <h2 className="text-2xl font-bold tracking-tight text-on-surface sm:text-3xl">
            3. Chat LLM Comparator — Newer Flash Models (Low → High)
          </h2>
          <p className="mt-1.5 text-sm text-on-surface-muted">
            Compare all 8 accessible Flash / Flash-Lite models with real Twiggy tool-calling (<code className="rounded bg-surface-oat px-1.5 py-0.5 text-xs">search_restaurants</code>), latency, features, and exact ₹ cost.
          </p>
        </div>

        <section className="mb-8 rounded-2xl border border-border bg-white p-5 shadow-xs">
          <div className="mb-3 flex flex-wrap items-center gap-2">
            {CHAT_PRESETS.map((p) => (
              <button
                key={p.id}
                type="button"
                onClick={() => {
                  setActiveChatPreset(p.id)
                  setChatPrompt(p.prompt)
                  setChatResults({})
                }}
                className={`rounded-full border px-3 py-1 text-xs font-semibold transition ${
                  activeChatPreset === p.id
                    ? 'border-primary bg-primary text-white'
                    : 'border-border bg-surface text-on-surface hover:bg-surface-oat'
                }`}
              >
                {p.label}
              </button>
            ))}
          </div>

          <textarea
            value={chatPrompt}
            maxLength={600}
            rows={2}
            onChange={(e) => setChatPrompt(e.target.value)}
            placeholder="Enter a chat / tool-calling prompt to test all Flash models…"
            className="w-full resize-none rounded-xl border border-border bg-surface px-3.5 py-2.5 text-sm text-on-surface focus:border-primary focus:outline-none"
          />

          <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
            <span className="text-xs text-on-surface-muted">{chatPrompt.length} / 600 chars · Real function-calling schema attached</span>
            <Button
              type="button"
              onClick={handleRunAllChat}
              disabled={!chatPrompt.trim() || chatRunningAll || chatModels.length === 0}
              className="inline-flex items-center gap-2"
            >
              <HiMiniSparkles className="h-4 w-4" />
              {chatRunningAll ? 'Testing all 8 models…' : 'Test All 8 Flash Models'}
            </Button>
          </div>
        </section>

        <section className="grid gap-4 md:grid-cols-2">
          {chatModels.map((m) => {
            const res = chatResults[m.id]
            const loading = Boolean(chatLoadingMap[m.id])
            const err = chatErrorMap[m.id]
            const badgeClass = TIER_BADGE_STYLES[m.tier] || 'bg-stone-100 text-stone-700 border-stone-200'

            return (
              <article
                key={m.id}
                className={`flex flex-col justify-between rounded-2xl border bg-white p-5 shadow-xs transition ${
                  m.is_current_default ? 'border-emerald-400 ring-1 ring-emerald-200' : 'border-border hover:border-primary/40'
                }`}
              >
                <div>
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className={`inline-block rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${badgeClass}`}>
                          {m.tier}
                        </span>
                        {m.is_current_default && (
                          <span className="rounded-full border border-emerald-300 bg-emerald-50 px-2 py-0.5 text-[10px] font-bold text-emerald-700">
                            Active in Genie ✓
                          </span>
                        )}
                      </div>
                      <h3 className="mt-2 text-base font-bold text-on-surface">{m.label}</h3>
                      <p className="text-[11px] font-mono text-on-surface-muted">{m.id}</p>
                    </div>
                    <div className="text-right">
                      <div className="text-lg font-bold text-on-surface">
                        {res ? formatInr(res.cost_inr) : '—'}
                      </div>
                      <div className="text-[11px] text-on-surface-muted">
                        ${m.input_per_1m_usd} / ${m.output_per_1m_usd} per 1M
                      </div>
                    </div>
                  </div>

                  <p className="mt-2 text-xs text-on-surface-muted">{m.note}</p>

                  <div className="mt-2.5 flex flex-wrap gap-1.5">
                    {m.features.map((feat) => (
                      <span
                        key={feat}
                        className="rounded-md border border-border bg-surface px-2 py-0.5 text-[10px] font-semibold text-on-surface-muted"
                      >
                        {feat}
                      </span>
                    ))}
                  </div>

                  {res && (
                    <div className="mt-3 space-y-2">
                      {res.tool_calls.length > 0 && (
                        <div className="rounded-xl border border-emerald-200 bg-emerald-50/70 p-2.5 text-xs">
                          <div className="font-bold text-emerald-800">Tool Call Fired ✓</div>
                          <pre className="mt-1 overflow-x-auto font-mono text-[11px] text-emerald-900">
                            {JSON.stringify(res.tool_calls[0], null, 2)}
                          </pre>
                        </div>
                      )}
                      {res.reply && (
                        <div className="rounded-xl border border-border bg-surface p-2.5 text-xs text-on-surface">
                          {res.reply}
                        </div>
                      )}
                      <div className="grid grid-cols-3 gap-2 rounded-xl bg-surface-oat/70 p-2 text-center">
                        <div>
                          <div className="text-[10px] font-medium uppercase text-on-surface-muted">In Tok</div>
                          <div className="text-xs font-bold text-on-surface">{res.input_tokens}</div>
                        </div>
                        <div>
                          <div className="text-[10px] font-medium uppercase text-on-surface-muted">Out Tok</div>
                          <div className="text-xs font-bold text-on-surface">{res.output_tokens}</div>
                        </div>
                        <div>
                          <div className="text-[10px] font-medium uppercase text-on-surface-muted">Latency</div>
                          <div className="text-xs font-bold text-on-surface">{(res.latency_ms / 1000).toFixed(2)}s</div>
                        </div>
                      </div>
                    </div>
                  )}

                  {err && (
                    <p className="mt-2 rounded-lg border border-red-200 bg-red-50 px-2.5 py-1.5 text-xs text-red-700">
                      {err}
                    </p>
                  )}
                </div>

                <div className="mt-4 flex flex-wrap items-center justify-between gap-2">
                  <button
                    type="button"
                    disabled={loading || !chatPrompt.trim()}
                    onClick={() => runChatOne(m.id)}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-primary px-3.5 py-2 text-xs font-semibold text-white transition hover:bg-primary/90 disabled:opacity-50"
                  >
                    <HiMiniSparkles className="h-4 w-4" />
                    {loading ? 'Testing…' : res ? 'Re-test' : 'Test Model'}
                  </button>
                  <button
                    type="button"
                    onClick={() => handleCopyChatWinner(m.id)}
                    className="inline-flex items-center gap-1 rounded-xl border border-border bg-white px-3 py-2 text-xs font-semibold text-on-surface transition hover:bg-surface-oat"
                  >
                    {chatCopiedId === m.id ? (
                      <>
                        <HiMiniCheck className="h-3.5 w-3.5 text-emerald-600" />
                        Copied!
                      </>
                    ) : (
                      <>
                        <HiMiniClipboardDocument className="h-3.5 w-3.5" />
                        Copy Winner
                      </>
                    )}
                  </button>
                </div>
              </article>
            )
          })}
        </section>

        {/* Chat LLM Cost Comparison Table */}
        <section className="mt-8 overflow-hidden rounded-2xl border border-border bg-white shadow-xs">
          <div className="border-b border-border px-5 py-3.5">
            <h3 className="text-sm font-bold text-on-surface">
              Chat LLM Feature &amp; Cost Comparison — 1,000 Turns &amp; Post-2026 Rates (INR)
            </h3>
            <p className="text-xs text-on-surface-muted">
              Typical full Genie turn averages ~35k input / ~400 output tokens (projected from official rate cards at 1 USD = ₹{usdToInr}).
            </p>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-surface text-[11px] uppercase tracking-wide text-on-surface-muted">
                <tr>
                  <th className="px-4 py-2.5">Model</th>
                  <th className="px-4 py-2.5">Rate (In / Out per 1M)</th>
                  <th className="px-4 py-2.5 text-right">Probe Latency</th>
                  <th className="px-4 py-2.5 text-right">Est. 40-Intent Eval</th>
                  <th className="px-4 py-2.5 text-right">Post-2026 Rate</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {chatModels.map((m) => {
                  const res = chatResults[m.id]
                  // Based on real v2.6 M6 eval totals: 1.43M input / 15.8k output tokens
                  const evalUsd = (1.43 * m.input_per_1m_usd) + (0.0158 * m.output_per_1m_usd)
                  const evalInr = evalUsd * usdToInr
                  const postUsd = (1.43 * m.post_2026_input_per_1m_usd) + (0.0158 * m.post_2026_output_per_1m_usd)
                  const postInr = postUsd * usdToInr
                  return (
                    <tr key={m.id} className="hover:bg-surface/60">
                      <td className="px-4 py-2.5 font-semibold text-on-surface">{m.label}</td>
                      <td className="px-4 py-2.5 font-mono text-on-surface-muted">
                        ${m.input_per_1m_usd.toFixed(2)} / ${m.output_per_1m_usd.toFixed(2)}
                      </td>
                      <td className="px-4 py-2.5 text-right">
                        {res ? `${(res.latency_ms / 1000).toFixed(2)}s` : '—'}
                      </td>
                      <td className="px-4 py-2.5 text-right font-semibold text-primary">
                        {formatInr(evalInr)}
                      </td>
                      <td className="px-4 py-2.5 text-right text-on-surface-muted">
                        {postInr > evalInr ? `${formatInr(postInr)} ($${m.post_2026_input_per_1m_usd}/$${m.post_2026_output_per_1m_usd})` : 'Same'}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </section>
      </main>
    </div>
  )
}

export default VoiceLabPage
