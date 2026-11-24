import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { Diagnosis } from '../api/client'
import { getReviewReasonText } from './reviewReasonText'
import { ResultCard } from './ResultCard'

const diagnosis: Diagnosis = {
  summary: 'Have the braking system inspected.',
  likely_causes: [
    {
      title: 'Worn brake pad',
      likelihood: 'medium',
      explanation: 'A worn pad can cause this symptom.',
    },
  ],
  confidence: 35,
  safety_critical: true,
  safety_category: 'brakes',
  can_drive: 'no',
  difficulty: 'professional_only',
  diy_cost: null,
  recommended_next_step: 'seek_professional_urgent',
  sources: [],
  missing_info: ['The dashboard light is not clear.'],
  explanation_md: 'Arrange a **professional** inspection.',
}

describe('ResultCard', () => {
  it('shows the safety banner and hides a null DIY cost', () => {
    render(<ResultCard result={diagnosis} />)

    expect(screen.getByText(/Safety-critical: Brakes/)).toBeInTheDocument()
    expect(screen.getByText('Have this checked by a professional before driving.')).toBeInTheDocument()
    expect(screen.queryByText(/DIY cost:/)).not.toBeInTheDocument()
  })

  it('maps known review reasons and preserves an unknown code', () => {
    expect(getReviewReasonText('low_confidence')).toBe(
      "The assistant isn't confident about this diagnosis.",
    )
    expect(getReviewReasonText('custom_reason')).toBe('custom_reason')
  })
})
