import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api, type UserPreferences } from '../api/client'
import { AccountPage } from './AccountPage'

vi.mock('../components/Header', () => ({ Header: () => null }))

const defaults: UserPreferences = {
  experience_level: 'intermediate',
  units: 'metric',
  detail_level: 'detailed',
  updated_at: null,
}

describe('AccountPage', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('saves explicitly selected preferences', async () => {
    vi.spyOn(api, 'getPreferences').mockResolvedValue(defaults)
    const update = vi.spyOn(api, 'updatePreferences').mockResolvedValue({
      ...defaults,
      experience_level: 'beginner',
      units: 'imperial',
    })
    render(<MemoryRouter><AccountPage /></MemoryRouter>)

    fireEvent.click(await screen.findByRole('radio', { name: /Beginner/ }))
    fireEvent.click(screen.getByRole('radio', { name: /Imperial/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Save preferences' }))

    await waitFor(() => {
      expect(update).toHaveBeenCalledWith({
        experience_level: 'beginner',
        units: 'imperial',
        detail_level: 'detailed',
      })
    })
    expect(await screen.findByRole('status')).toHaveTextContent('Preferences saved.')
  })

  it('forgets saved preferences and restores the defaults', async () => {
    vi.spyOn(api, 'getPreferences').mockResolvedValue({
      ...defaults,
      experience_level: 'expert',
      units: 'imperial',
      detail_level: 'brief',
    })
    const forget = vi.spyOn(api, 'forgetPreferences').mockResolvedValue(defaults)
    render(<MemoryRouter><AccountPage /></MemoryRouter>)

    fireEvent.click(await screen.findByRole('button', { name: 'Forget preferences' }))

    await waitFor(() => expect(forget).toHaveBeenCalledOnce())
    expect(screen.getByRole('radio', { name: /Intermediate/ })).toBeChecked()
    expect(screen.getByRole('radio', { name: /Metric/ })).toBeChecked()
    expect(screen.getByRole('radio', { name: /Detailed/ })).toBeChecked()
    expect(await screen.findByRole('status')).toHaveTextContent(
      'Preferences reset to the defaults.',
    )
  })
})
