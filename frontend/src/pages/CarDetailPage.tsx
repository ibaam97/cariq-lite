import { useEffect, useState, type FormEvent } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api, type Car, type Document, toErrorMessage } from '../api/client'
import { Header } from '../components/Header'
import { formatMileage, usePreferences } from '../api/usePreferences'

const MAX_PDF_BYTES = 25 * 1024 * 1024

export function CarDetailPage() {
  const { preferences, preferencesError } = usePreferences()
  const { carId } = useParams()
  const navigate = useNavigate()
  const [car, setCar] = useState<Car | null>(null)
  const [documents, setDocuments] = useState<Document[]>([])
  const [file, setFile] = useState<File | null>(null)
  const [loading, setLoading] = useState(true)
  const [uploading, setUploading] = useState(false)
  const [startingChat, setStartingChat] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [deleteCandidate, setDeleteCandidate] = useState<string | null>(null)
  const [hasPendingDocuments, setHasPendingDocuments] = useState(false)
  const [replaceTarget, setReplaceTarget] = useState<Document | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  useEffect(() => {
    let active = true
    async function load() {
      if (!carId) return
      try {
        const [carResponse, documentResponse] = await Promise.all([
          api.getCar(carId),
          api.getDocuments(carId),
        ])
        if (active) {
          setCar(carResponse)
          setDocuments(documentResponse)
          setHasPendingDocuments(documentResponse.some((document) => document.status === 'pending'))
        }
      } catch (caught) {
        if (active) setError(toErrorMessage(caught))
      } finally {
        if (active) setLoading(false)
      }
    }
    void load()
    return () => { active = false }
  }, [carId])

  useEffect(() => {
    if (!carId || !hasPendingDocuments) return
    let active = true
    const timer = window.setInterval(() => {
      // The list endpoint only reads stored status; fetching a pending document
      // individually is what checks its Knowledge Base ingestion job.
      api.getDocuments(carId)
        .then((items) => Promise.all(
          items.map((document) => (
            document.status === 'pending' ? api.getDocument(carId, document.id) : document
          )),
        ))
        .then((items) => {
          if (!active) return
          setDocuments(items)
          setHasPendingDocuments(items.some((document) => document.status === 'pending'))
        })
        .catch((caught: unknown) => {
          if (active) setError(toErrorMessage(caught))
        })
    }, 3000)
    return () => {
      active = false
      window.clearInterval(timer)
    }
  }, [carId, hasPendingDocuments])

  async function uploadManual(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!carId || !file) return
    const form = event.currentTarget
    setError(null)
    const validName = file.name.toLowerCase().endsWith('.pdf')
    if (!validName) {
      setError('Choose a PDF file.')
      return
    }
    if (file.size > MAX_PDF_BYTES) {
      setError('PDF must be 25 MB or smaller.')
      return
    }
    setUploading(true)
    setNotice(null)
    try {
      const target = replaceTarget
      const saved = target
        ? await api.replaceDocument(carId, target.id, file)
        : await api.uploadDocument(carId, file)
      if (documents.some((document) => document.id === saved.id)) {
        // The server recognised identical content and did not re-ingest it.
        setNotice('This manual is already up to date — nothing was re-uploaded.')
      } else if (target) {
        // The old version is superseded server-side; refresh the list to show it.
        setDocuments(await api.getDocuments(carId))
        setNotice(`Replaced ${target.filename}. The new version is being prepared for search.`)
      } else {
        setDocuments((current) => [...current, saved])
      }
      setHasPendingDocuments(saved.status === 'pending' || hasPendingDocuments)
      setReplaceTarget(null)
      setFile(null)
      form.reset()
    } catch (caught) {
      setError(toErrorMessage(caught))
    } finally {
      setUploading(false)
    }
  }

  async function deleteDocument(documentId: string) {
    if (!carId) return
    setError(null)
    try {
      await api.deleteDocument(carId, documentId)
      setDocuments((current) => current.filter((document) => document.id !== documentId))
      setDeleteCandidate(null)
    } catch (caught) {
      setError(toErrorMessage(caught))
    }
  }

  async function startChat() {
    if (!carId) return
    setStartingChat(true)
    setError(null)
    try {
      const conversation = await api.createConversation(carId)
      navigate(`/conversations/${conversation.id}`, { state: { carId } })
    } catch (caught) {
      setError(toErrorMessage(caught))
    } finally {
      setStartingChat(false)
    }
  }

  if (loading) {
    return <main className="app-shell"><Header /><p className="loading">Loading car…</p></main>
  }
  if (!car) {
    return (
      <main className="app-shell">
        <Header />
        <div className="alert error" role="alert">{error ?? 'Car not found.'}</div>
        <p><Link to="/cars">Back to cars</Link></p>
      </main>
    )
  }

  const hasReadyManual = documents.some((document) => document.status === 'ready')
  return (
    <main className="app-shell">
      <Header />
      <div className="page-heading vehicle-heading">
        <p className="eyebrow"><Link to="/cars">Your garage</Link> / vehicle</p>
        <h1>{car.make} {car.model}</h1>
        <p className="muted">{car.year} · {formatMileage(car.mileage, preferences?.units ?? 'metric')}</p>
      </div>
      {error && <div className="alert error" role="alert">{error}</div>}
      {notice && <div className="alert" role="status">{notice}</div>}
      {preferencesError && <div className="alert error" role="alert">Preferences could not be loaded: {preferencesError}</div>}

      <section className="panel stack manual-panel">
        <div>
          <h2>Vehicle manuals</h2>
        </div>
        {!hasReadyManual && (
          <div className="alert warning">
            {documents.length
              ? 'No manual is ready yet. Chat answers won’t use these files until one is ready.'
              : 'Add a PDF so your chat can cite pages from your manual.'}
          </div>
        )}
        {documents.length > 0 && (
          <div>
            {documents.map((document) => (
              <div className="document-row" key={document.id}>
                <div>
                  <div className="inline-actions">
                    <span className="document-name">{document.filename}</span>
                    <span className={`badge ${document.status}`}>{document.status}</span>
                  </div>
                  {document.error && <p className="document-error">{document.error}</p>}
                  {document.status === 'pending' && <p className="muted">Preparing this manual for search…</p>}
                  {document.status === 'superseded' && (
                    <p className="muted">
                      Replaced{document.superseded_at ? ` on ${new Date(document.superseded_at).toLocaleDateString()}` : ''}; no longer used in answers.
                    </p>
                  )}
                  {document.status === 'ready' && replaceTarget?.id !== document.id && (
                    <button className="button secondary small" onClick={() => { setReplaceTarget(document); setNotice(null) }} style={{ marginTop: 9, marginRight: 8 }} type="button">Replace manual</button>
                  )}
                  {deleteCandidate === document.id ? (
                    <div className="inline-actions" style={{ marginTop: 9 }}>
                      <span>Delete this manual?</span>
                      <button className="button danger small" onClick={() => void deleteDocument(document.id)} type="button">Delete</button>
                      <button className="button secondary small" onClick={() => setDeleteCandidate(null)} type="button">Keep</button>
                    </div>
                  ) : (
                    <button className="button secondary small" onClick={() => setDeleteCandidate(document.id)} style={{ marginTop: 9 }} type="button">Delete manual</button>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
        {replaceTarget && (
          <div className="alert warning inline-actions" style={{ justifyContent: 'space-between' }}>
            <span>Choose the new version of <strong>{replaceTarget.filename}</strong>. The old version stops being used once you upload.</span>
            <button className="button secondary small" onClick={() => setReplaceTarget(null)} type="button">Cancel</button>
          </div>
        )}
        <form className="attachment-row" onSubmit={uploadManual}>
          <label className="file-picker">
            <svg aria-hidden="true" viewBox="0 0 24 24">
              <path d="M12 16V4m0 0L7.5 8.5M12 4l4.5 4.5M5 14.5v3A2.5 2.5 0 0 0 7.5 20h9a2.5 2.5 0 0 0 2.5-2.5v-3" />
            </svg>
            <span className="file-copy">
              <strong>{file?.name ?? 'Choose a manual PDF'}</strong>
              <span>{file ? 'Ready to upload' : 'PDF format · Up to 25 MB'}</span>
            </span>
            <input
              accept=".pdf,application/pdf"
              aria-label="Choose a vehicle manual PDF"
              className="picker-input"
              id="manual-file"
              onChange={(event) => setFile(event.target.files?.[0] ?? null)}
              required
              type="file"
            />
          </label>
          <button className="button attachment-submit" disabled={!file || uploading} type="submit">
            {uploading ? 'Uploading…' : replaceTarget ? 'Replace manual' : 'Upload manual'}
          </button>
        </form>
      </section>

      <section className="panel inline-actions chat-start-panel" style={{ justifyContent: 'space-between', marginTop: 18 }}>
        <div>
          <p className="eyebrow">Ask about a fault</p>
          <h2>Start a chat</h2>
        </div>
        <button className="button" disabled={startingChat} onClick={() => void startChat()} type="button">
          {startingChat ? 'Starting…' : 'Start a chat'}
        </button>
      </section>
    </main>
  )
}
