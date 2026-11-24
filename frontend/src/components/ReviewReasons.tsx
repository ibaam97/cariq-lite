import { getReviewReasonText } from './reviewReasonText'

export function ReviewReasons({ reasons }: { reasons: string[] }) {
  if (!reasons.length) return null
  return (
    <ul className="reason-list">
      {reasons.map((reason, index) => (
        <li key={`${reason}-${index}`}>{getReviewReasonText(reason)}</li>
      ))}
    </ul>
  )
}
