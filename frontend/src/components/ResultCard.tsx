import ReactMarkdown from 'react-markdown'
import type {
  Conversation,
  Diagnosis,
  ImageExtraction,
  DiagnosisTurn,
  UserPreferences,
} from '../api/client'
import { ReviewReasons } from './ReviewReasons'

type Source = NonNullable<Conversation['sources']>[number]

function sourceText(source: Source, key: string): string | null {
  const value = source[key]
  if (typeof value === 'string') return value
  if (typeof value === 'number') return String(value)
  return null
}

const safetyLabels: Record<string, string> = {
  brakes: 'Brakes',
  steering: 'Steering',
  tyres: 'Tyres',
  airbags_srs: 'Airbags / SRS',
  seatbelts: 'Seatbelts',
  structural_suspension: 'Structure / suspension',
  fuel_leak: 'Fuel leak',
}

const driveLabels = {
  yes: 'Yes',
  with_caution: 'With caution',
  no: 'No',
  unknown: 'Unknown',
} as const

const difficultyLabels = {
  diy_easy: 'Easy DIY',
  diy_moderate: 'Moderate DIY',
  professional_only: 'Professional only',
} as const

const nextStepLabels = {
  monitor: 'Monitor the issue',
  diy_fix: 'DIY fix',
  book_garage: 'Book a garage',
  seek_professional_urgent: 'Seek professional help urgently',
} as const

export function ImageSummary({ extraction }: { extraction: ImageExtraction }) {
  const warningLights = extraction.warning_lights ?? []
  const visibleText = extraction.visible_text ?? []
  const lights = warningLights
    .map((light) => `${light.name} (${light.colour})`)
    .join(', ')
  return (
    <p className="image-note">
      What we saw in your photo: {extraction.image_type.replaceAll('_', ' ')}
      {lights ? ` · ${lights}` : ''} · {extraction.quality} quality
      {visibleText.length ? ` · Text: ${visibleText.join(', ')}` : ''}
    </p>
  )
}

export function ResultCard({
  result,
  sources,
  needsReview = false,
  reviewReasons = [],
  imageExtraction,
  preferences,
}: {
  result: Diagnosis
  sources?: NonNullable<Conversation['sources']> | DiagnosisTurn['sources']
  needsReview?: boolean
  reviewReasons?: string[]
  imageExtraction?: ImageExtraction | null
  preferences?: UserPreferences | null
}) {
  const cost = result.diy_cost
  const lowConfidence = result.confidence < 40
  const confidenceLabel = lowConfidence ? 'Low confidence' : `${result.confidence}% confidence`

  return (
    <article className="panel diagnosis-card" aria-label="Diagnosis result">
      {result.safety_critical && (
        <div className="safety-banner" role="alert">
          <strong>Safety-critical: {safetyLabels[result.safety_category ?? ''] ?? result.safety_category}</strong>
          Have this checked by a professional before driving.
        </div>
      )}
      <div className="inline-actions" style={{ justifyContent: 'space-between' }}>
        <h2>Diagnosis</h2>
        <div className="inline-actions">
          <span className={`badge ${result.can_drive === 'yes' ? 'yes' : result.can_drive === 'no' ? 'no' : result.can_drive === 'with_caution' ? 'caution' : 'unknown'}`}>
            Can I drive? {driveLabels[result.can_drive]}
          </span>
          {needsReview && <span className="badge review">Needs review</span>}
        </div>
      </div>
      <p>{result.summary}</p>
      {needsReview && <ReviewReasons reasons={reviewReasons} />}
      <section className="next-step">
        <h3>Recommended next step</h3>
        <p>{nextStepLabels[result.recommended_next_step]}</p>
      </section>

      <section>
        <h3>{preferences?.experience_level === 'beginner' ? 'What could be causing this' : preferences?.experience_level === 'expert' ? 'Potential causes' : 'Likely causes'}</h3>
        {preferences?.experience_level === 'beginner' && preferences.detail_level === 'detailed' && (
          <p>These are possibilities, not confirmed faults. A mechanic can check them.</p>
        )}
        <ol className="cause-list">
          {result.likely_causes.map((cause, index) => (
            <li key={`${cause.title}-${index}`}>
              <strong>{cause.title}</strong>
              <span className="badge likelihood">{cause.likelihood}</span>
              <p>{cause.explanation}</p>
            </li>
          ))}
        </ol>
      </section>

      <section>
        <h3>Confidence</h3>
        <div className="confidence-row">
          <span>{confidenceLabel}</span>
          <div
            className="confidence-track"
            role="progressbar"
            aria-label="Diagnosis confidence"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={result.confidence}
          >
            <div className={`confidence-fill ${lowConfidence ? 'low' : ''}`} style={{ width: `${result.confidence}%` }} />
          </div>
          <strong>{result.confidence}%</strong>
        </div>
      </section>

      <section className="inline-actions">
        <span className="badge">{difficultyLabels[result.difficulty]}</span>
        {cost && (
          <span className="badge">
            DIY cost: {new Intl.NumberFormat(undefined, { style: 'currency', currency: cost.currency }).format(cost.min_minor / 100)}
            {'–'}
            {new Intl.NumberFormat(undefined, { style: 'currency', currency: cost.currency }).format(cost.max_minor / 100)}
          </span>
        )}
      </section>

      <section className="diagnosis-section">
        <h3>More detail</h3>
        <div className="markdown"><ReactMarkdown>{result.explanation_md}</ReactMarkdown></div>
      </section>

      <section className="diagnosis-section">
        <h3>Sources from your manual</h3>
        {sources?.length ? (
          <ul className="source-list">
            {sources.map((source, index) => {
              const filename = sourceText(source, 'filename') ?? 'Manual'
              const page = sourceText(source, 'page')
              const excerpt = sourceText(source, 'excerpt')
              return (
                <li key={`${filename}-${page ?? 'na'}-${index}`}>
                  <strong>{filename}{page ? `, p. ${page}` : ''}</strong>
                  {excerpt && <details><summary>Read excerpt</summary><p>{excerpt}</p></details>}
                </li>
              )
            })}
          </ul>
        ) : (
          <p className="muted">No passages from your manual were used.</p>
        )}
      </section>

      {(result.missing_info ?? []).length > 0 && (
        <section className="diagnosis-section">
          <h3>What we don't know</h3>
          <ul className="missing-list">
            {(result.missing_info ?? []).map((item, index) => <li key={`${item}-${index}`}>{item}</li>)}
          </ul>
        </section>
      )}
      {imageExtraction && (
        <section className="diagnosis-section">
          <ImageSummary extraction={imageExtraction} />
        </section>
      )}
    </article>
  )
}
