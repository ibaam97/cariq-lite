import type { CSSProperties } from 'react'
import type { Diagnosis } from '../api/client'

const driveLabels = {
  yes: 'Yes',
  with_caution: 'With caution',
  no: 'No',
  unknown: 'Unknown',
} as const

// Matches the server's review threshold: below this the result is flagged.
const LOW_CONFIDENCE = 40
const TICKS = [0, 20, 40, 60, 80, 100]

function Lamp({ verdict }: { verdict: Diagnosis['can_drive'] }) {
  return (
    <svg aria-hidden="true" className="lamp" viewBox="0 0 48 48">
      {verdict === 'yes' && <path d="M24 5a19 19 0 1 0 0 38 19 19 0 0 0 0-38Zm-8.5 19.5 6 6 11.5-12.5" />}
      {verdict === 'unknown' && (
        <path d="M24 5a19 19 0 1 0 0 38 19 19 0 0 0 0-38Zm-5.5 14.5a5.5 5.5 0 1 1 7.8 5c-1.5.8-2.3 1.7-2.3 3.5M24 34v.1" />
      )}
      {(verdict === 'no' || verdict === 'with_caution') && (
        <path d="M24 6 4.5 40.5h39L24 6Zm0 13v10.5M24 34.9v.1" />
      )}
    </svg>
  )
}

function ConfidenceDial({ confidence }: { confidence: number }) {
  const low = confidence < LOW_CONFIDENCE
  const sweep = {
    '--needle': `${confidence * 1.8 - 90}deg`,
    '--filled': confidence,
  } as CSSProperties
  return (
    <div className="dial">
      <svg
        aria-label="Diagnosis confidence"
        aria-valuemax={100}
        aria-valuemin={0}
        aria-valuenow={confidence}
        role="progressbar"
        style={sweep}
        viewBox="0 0 160 92"
      >
        <path className="dial-track" d="M16 80a64 64 0 0 1 128 0" pathLength={100} />
        <path className="dial-fill" d="M16 80a64 64 0 0 1 128 0" pathLength={100} />
        {TICKS.map((tick) => (
          <path className="dial-tick" d="M27 80h8" key={tick} transform={`rotate(${tick * 1.8} 80 80)`} />
        ))}
        <g className="dial-needle">
          <path d="M80 80V30" />
        </g>
        <circle className="dial-hub" cx="80" cy="80" r="6" />
      </svg>
      <p><strong>{confidence}%</strong> {low ? 'Low confidence' : 'confidence'}</p>
    </div>
  )
}

export function InstrumentCluster({
  confidence,
  needsReview,
  verdict,
}: {
  confidence: number
  needsReview: boolean
  verdict: Diagnosis['can_drive']
}) {
  return (
    <div className={`cluster ${verdict}`}>
      <div className="cluster-verdict">
        <Lamp verdict={verdict} />
        <div>
          <p className="verdict">Can I drive? {driveLabels[verdict]}</p>
          {needsReview && <span className="badge review">Needs review</span>}
        </div>
      </div>
      <ConfidenceDial confidence={confidence} />
    </div>
  )
}
