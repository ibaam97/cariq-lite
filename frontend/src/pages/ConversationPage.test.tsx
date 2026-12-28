import { render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api, type Conversation } from '../api/client'
import { ConversationPage } from './ConversationPage'

const summary = 'The rear wiper blade is worn.'

function conversation(closingText: string): Conversation {
  return {
    id: 'conv-1',
    car_id: 'car-1',
    status: 'complete',
    messages: [
      { id: 'm1', role: 'user', content: 'The rear wiper leaves streaks.', image_extraction: null },
      { id: 'm2', role: 'assistant', content: closingText, image_extraction: null },
    ],
    result: {
      summary,
      likely_causes: [],
      confidence: 88,
      safety_critical: false,
      safety_category: null,
      can_drive: 'yes',
      difficulty: 'diy_easy',
      diy_cost: null,
      recommended_next_step: 'diy_fix',
      sources: [],
      missing_info: [],
      explanation_md: 'Fit a new blade.',
    },
    sources: [],
    needs_review: false,
    review_reasons: [],
  } as unknown as Conversation
}

function renderConversation(closingText: string) {
  vi.spyOn(api, 'getConversation').mockResolvedValue(conversation(closingText))
  vi.spyOn(api, 'getPreferences').mockResolvedValue({
    experience_level: 'intermediate', units: 'metric', detail_level: 'detailed', updated_at: null,
  })
  render(
    <MemoryRouter initialEntries={['/conversations/conv-1']}>
      <Routes><Route path="/conversations/:conversationId" element={<ConversationPage />} /></Routes>
    </MemoryRouter>,
  )
}

describe('ConversationPage', () => {
  afterEach(() => vi.restoreAllMocks())

  it('shows the closing summary once, in the result card', async () => {
    renderConversation(summary)
    expect(await screen.findByText('Can I drive? Yes')).toBeInTheDocument()
    expect(screen.getAllByText(summary)).toHaveLength(1)
    expect(screen.getByRole('progressbar', { name: 'Diagnosis confidence' }))
      .toHaveAttribute('aria-valuenow', '88')
  })

  it('keeps a closing message that says something the card does not', async () => {
    renderConversation('Do not drive until this is checked.')
    expect(await screen.findByText('Do not drive until this is checked.')).toBeInTheDocument()
    expect(screen.getByText(summary)).toBeInTheDocument()
  })
})
