import { ReviewReasons } from './ReviewReasons'

export function BlockedCard({
  message,
  reviewReasons,
}: {
  message: string
  reviewReasons: string[]
}) {
  return (
    <section className="blocked-card" aria-label="Blocked diagnosis">
      <div className="inline-actions" style={{ justifyContent: 'space-between' }}>
        <h2>Diagnosis withheld</h2>
        <span className="badge review">Needs review</span>
      </div>
      <p>{message}</p>
      <ReviewReasons reasons={reviewReasons} />
    </section>
  )
}
