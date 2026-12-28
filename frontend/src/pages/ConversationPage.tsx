import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Link, useLocation, useParams } from 'react-router-dom'
import {
  api,
  type Conversation,
  type Diagnosis,
  type ImageExtraction,
  type Message,
  toErrorMessage,
} from '../api/client'
import { BlockedCard } from '../components/BlockedCard'
import { Header } from '../components/Header'
import { ImageSummary, ResultCard } from '../components/ResultCard'
import { describeTurnFailure } from './turnFailure'
import { usePreferences } from '../api/usePreferences'

type ChatEntry = {
  key: string
  role: Message['role']
  content: string
  photo?: File | null
  photoUrl?: string
  imageExtraction?: ImageExtraction | null
  error?: string
  errorKind?: 'error' | 'notice'
  retryable?: boolean
}

type FinalTurn =
  | {
      kind: 'result'
      result: Diagnosis
      sources: NonNullable<Conversation['sources']>
      needsReview: boolean
      reviewReasons: string[]
      imageExtraction: ImageExtraction | null
    }
  | { kind: 'blocked'; message: string; reviewReasons: string[] }

const MAX_IMAGE_BYTES = 5 * 1024 * 1024
const ALLOWED_IMAGE_TYPES = ['image/jpeg', 'image/png', 'image/webp']
const ALLOWED_IMAGE_EXTENSIONS = ['.jpg', '.jpeg', '.png', '.webp']

function routeCarId(state: unknown): string | null {
  if (typeof state !== 'object' || state === null || !('carId' in state)) return null
  return typeof state.carId === 'string' ? state.carId : null
}

export function ConversationPage() {
  const { preferences, preferencesError } = usePreferences()
  const { conversationId } = useParams()
  const location = useLocation()
  const carId = routeCarId(location.state)
  const [entries, setEntries] = useState<ChatEntry[]>([])
  const [status, setStatus] = useState<Conversation['status']>('active')
  const [finalTurn, setFinalTurn] = useState<FinalTurn | null>(null)
  const [content, setContent] = useState('')
  const [photo, setPhoto] = useState<File | null>(null)
  const [photoPreviewUrl, setPhotoPreviewUrl] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [sending, setSending] = useState(false)
  const [elapsedSeconds, setElapsedSeconds] = useState(0)
  const [error, setError] = useState<string | null>(null)
  const fileInput = useRef<HTMLInputElement>(null)
  const startedAt = useRef(0)
  const photoPreviewUrlRef = useRef<string | null>(null)
  const previewUrls = useRef(new Set<string>())

  useEffect(() => () => {
    previewUrls.current.forEach((url) => URL.revokeObjectURL(url))
    previewUrls.current.clear()
  }, [])

  useEffect(() => {
    let active = true
    async function loadConversation() {
      if (!conversationId) return
      try {
        const conversation = await api.getConversation(conversationId)
        if (!active) return
        setStatus(conversation.status)
        setEntries(conversation.messages.map((message) => ({
          key: message.id,
          role: message.role,
          content: message.content,
          imageExtraction: message.image_extraction,
        })))
        if (conversation.result) {
          setFinalTurn({
            kind: 'result',
            result: conversation.result,
            sources: conversation.sources ?? [],
            needsReview: conversation.needs_review ?? false,
            reviewReasons: conversation.review_reasons ?? [],
            imageExtraction: null,
          })
        } else if (conversation.status === 'complete') {
          const blockedMessage = [...conversation.messages]
            .reverse()
            .find((message) => message.role === 'assistant')?.content
          if (blockedMessage) {
            setFinalTurn({
              kind: 'blocked',
              message: blockedMessage,
              reviewReasons: conversation.review_reasons ?? [],
            })
          } else {
            setError('The completed conversation did not include its blocked response.')
          }
        }
      } catch (caught) {
        if (active) setError(toErrorMessage(caught))
      } finally {
        if (active) setLoading(false)
      }
    }
    void loadConversation()
    return () => { active = false }
  }, [conversationId])

  useEffect(() => {
    if (!sending) return
    const timer = window.setInterval(() => {
      setElapsedSeconds(Math.floor((Date.now() - startedAt.current) / 1000))
    }, 1000)
    return () => window.clearInterval(timer)
  }, [sending])

  async function sendTurn(
    messageText: string,
    image: File | null,
    existingKey?: string,
    imagePreviewUrl?: string | null,
  ) {
    if (!conversationId || sending) return
    const key = existingKey ?? crypto.randomUUID()
    if (!existingKey) {
      setEntries((current) => [
        ...current,
        {
          key,
          role: 'user',
          content: messageText,
          photo: image,
          photoUrl: imagePreviewUrl ?? undefined,
        },
      ])
    } else {
      setEntries((current) => current.map((entry) =>
        entry.key === key
          ? { ...entry, error: undefined, errorKind: undefined, retryable: false }
          : entry,
      ))
    }
    setSending(true)
    setElapsedSeconds(0)
    startedAt.current = Date.now()
    setError(null)
    try {
      const response = await api.sendMessage(conversationId, messageText, image)
      if (response.type === 'question') {
        setEntries((current) => [
          ...current,
          {
            key: crypto.randomUUID(),
            role: 'assistant',
            content: response.question,
            imageExtraction: response.image_extraction,
          },
        ])
      } else if (response.type === 'result') {
        setEntries((current) => [
          ...current,
          {
            key: crypto.randomUUID(),
            role: 'assistant',
            content: response.result.summary,
          },
        ])
        setFinalTurn({
          kind: 'result',
          result: response.result,
          sources: response.sources,
          needsReview: response.needs_review,
          reviewReasons: response.review_reasons,
          imageExtraction: response.image_extraction ?? null,
        })
        setStatus('complete')
      } else {
        setEntries((current) => [
          ...current,
          { key: crypto.randomUUID(), role: 'assistant', content: response.message },
        ])
        setFinalTurn({
          kind: 'blocked',
          message: response.message,
          reviewReasons: response.review_reasons,
        })
        setStatus('complete')
      }
      setContent('')
      setPhoto(null)
      setPhotoPreviewUrl(null)
      photoPreviewUrlRef.current = null
      if (fileInput.current) fileInput.current.value = ''
    } catch (caught) {
      const failure = describeTurnFailure(caught)
      setEntries((current) => current.map((entry) =>
        entry.key === key
          ? {
              ...entry,
              error: failure.message,
              errorKind: failure.kind,
              retryable: failure.retryable,
            }
          : entry,
      ))
    } finally {
      setSending(false)
    }
  }

  function submitMessage(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!content.trim()) {
      setError('Enter a message before sending.')
      return
    }
    void sendTurn(content, photo, undefined, photoPreviewUrl)
  }

  function clearSelectedPhoto() {
    const currentUrl = photoPreviewUrlRef.current
    if (currentUrl && !entries.some((entry) => entry.photoUrl === currentUrl)) {
      URL.revokeObjectURL(currentUrl)
      previewUrls.current.delete(currentUrl)
    }
    photoPreviewUrlRef.current = null
    setPhotoPreviewUrl(null)
    setPhoto(null)
    if (fileInput.current) fileInput.current.value = ''
  }

  function selectPhoto(file: File | null) {
    setError(null)
    if (!file) {
      clearSelectedPhoto()
      return
    }
    const extension = `.${file.name.split('.').pop()?.toLowerCase() ?? ''}`
    if (
      !ALLOWED_IMAGE_EXTENSIONS.includes(extension) ||
      (file.type !== '' && !ALLOWED_IMAGE_TYPES.includes(file.type))
    ) {
      setError('Choose a JPEG, PNG, or WEBP image.')
      clearSelectedPhoto()
      return
    }
    if (file.size > MAX_IMAGE_BYTES) {
      setError('Image must be 5 MB or smaller.')
      clearSelectedPhoto()
      return
    }
    const currentUrl = photoPreviewUrlRef.current
    if (currentUrl && !entries.some((entry) => entry.photoUrl === currentUrl)) {
      URL.revokeObjectURL(currentUrl)
      previewUrls.current.delete(currentUrl)
    }
    const previewUrl = URL.createObjectURL(file)
    photoPreviewUrlRef.current = previewUrl
    previewUrls.current.add(previewUrl)
    setPhotoPreviewUrl(previewUrl)
    setPhoto(file)
  }

  if (loading) {
    return <main className="app-shell"><Header /><p className="loading">Loading conversation…</p></main>
  }

  // The result card repeats the closing assistant message, so show it only once.
  const lastEntry = entries.at(-1)
  const closingText = finalTurn?.kind === 'result' ? finalTurn.result.summary : finalTurn?.message
  const visibleEntries = lastEntry?.role === 'assistant' && lastEntry.content === closingText
    ? entries.slice(0, -1)
    : entries

  return (
    <main className="app-shell">
      <Header />
      <div className="page-heading chat-heading">
        <p className="eyebrow"><Link to={carId ? `/cars/${carId}` : '/cars'}>Back to {carId ? 'your car' : 'cars'}</Link></p>
        <h1>Vehicle chat</h1>
      </div>
      {error && <div className="alert error" role="alert">{error}</div>}
      {preferencesError && <div className="alert error" role="alert">Preferences could not be loaded: {preferencesError}</div>}
      <section className="chat-panel">
        {!error && entries.length === 0 && status === 'active' && (
          <div className="chat-intro">
            <h2>What changed with your car?</h2>
            <p>Describe what you noticed and when it happens. If a warning light is on, a dashboard photo can help.</p>
          </div>
        )}
        <div className="chat-list" aria-live="polite">
          {visibleEntries.map((entry) => (
            <div className={`chat-message ${entry.role}`} key={entry.key}>
              <span className="message-label">{entry.role === 'user' ? 'You' : 'CarIQ Lite'}</span>
              <p>{entry.content}</p>
              {entry.photoUrl && <img className="photo-preview" src={entry.photoUrl} alt="Attached photo" />}
              {entry.imageExtraction && <ImageSummary extraction={entry.imageExtraction} />}
              {entry.error && entry.errorKind === 'notice' && (
                <div className="chat-notice" role="status">
                  <strong>Not a car question — this message wasn't sent to the assistant.</strong>
                  <p>{entry.error}</p>
                </div>
              )}
              {entry.error && entry.errorKind !== 'notice' && (
                <div className="chat-error" role="alert">
                  {entry.error}
                  {entry.retryable && (
                    <div>
                      <button
                        className="button secondary small"
                        disabled={sending}
                        onClick={() => void sendTurn(entry.content, entry.photo ?? null, entry.key, entry.photoUrl)}
                        type="button"
                      >
                        Try again
                      </button>
                    </div>
                  )}
                </div>
              )}
            </div>
          ))}
          {finalTurn?.kind === 'result' && (
            <ResultCard
              imageExtraction={finalTurn.imageExtraction}
              needsReview={finalTurn.needsReview}
              preferences={preferences}
              result={finalTurn.result}
              reviewReasons={finalTurn.reviewReasons}
              sources={finalTurn.sources}
            />
          )}
          {finalTurn?.kind === 'blocked' && (
            <BlockedCard message={finalTurn.message} reviewReasons={finalTurn.reviewReasons} />
          )}
        </div>
        {sending && (
          <div className="chat-message assistant working">
            <span className="working-lamp" aria-hidden="true" />
            <p role="status">Analysing… {elapsedSeconds} s</p>
          </div>
        )}

        {status === 'complete' ? (
          <div className="chat-complete">
            This diagnosis is complete.{' '}
            <Link className="button-link" to={carId ? `/cars/${carId}` : '/cars'}>Start a new chat</Link>
          </div>
        ) : (
          <form className="chat-composer" onSubmit={submitMessage}>
            <div className="field">
              <label htmlFor="message">Describe the fault or answer the question</label>
              <textarea
                id="message"
                maxLength={2000}
                onChange={(event) => setContent(event.target.value)}
                placeholder="What are you noticing?"
                value={content}
                disabled={sending}
              />
            </div>
            <div className="attachment-row">
              <label className="file-picker">
                {photoPreviewUrl ? (
                  <img className="attachment-thumb" src={photoPreviewUrl} alt="Attached photo preview" />
                ) : (
                  <svg aria-hidden="true" viewBox="0 0 24 24">
                    <path d="M3 8h4l2-3h6l2 3h4v12H3z" />
                    <circle cx="12" cy="13" r="3" />
                  </svg>
                )}
                <span className="file-copy">
                  <strong>{photo?.name ?? 'Add a photo (optional)'}</strong>
                  <span id="photo-hint">{photo ? 'Choose a different photo' : 'JPEG, PNG or WebP up to 5 MB'}</span>
                </span>
                <input
                  accept="image/jpeg,image/png,image/webp,.jpg,.jpeg,.png,.webp"
                  aria-label={photo ? 'Choose a different photo' : 'Add a photo (optional)'}
                  aria-describedby="photo-hint"
                  className="picker-input"
                  disabled={sending}
                  onChange={(event) => selectPhoto(event.target.files?.[0] ?? null)}
                  ref={fileInput}
                  type="file"
                />
              </label>
              {photo && (
                  <button
                    className="button secondary small"
                    disabled={sending}
                    onClick={clearSelectedPhoto}
                    type="button"
                  >
                    Remove photo
                  </button>
              )}
              <button className="button attachment-submit" disabled={sending || !content.trim()} type="submit">
                {sending ? 'Analysing…' : 'Send message'}
              </button>
            </div>
          </form>
        )}
      </section>
    </main>
  )
}
