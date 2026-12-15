import { act, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api, type Document } from '../api/client'
import { CarDetailPage } from './CarDetailPage'

vi.mock('../components/Header', () => ({ Header: () => null }))

const pending: Document = {
  id: 'doc-1',
  car_id: 'car-1',
  filename: 'manual.pdf',
  status: 'pending',
  error: null,
  created_at: '2026-01-01T00:00:00Z',
} as Document

describe('CarDetailPage', () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    vi.spyOn(api, 'getCar').mockResolvedValue({
      id: 'car-1', make: 'Ford', model: 'Focus', year: 2018, mileage: 60000,
    } as Awaited<ReturnType<typeof api.getCar>>)
    vi.spyOn(api, 'getDocuments').mockResolvedValue([pending])
    vi.spyOn(api, 'getPreferences').mockResolvedValue({
      experience_level: 'intermediate', units: 'imperial', detail_level: 'detailed', updated_at: null,
    })
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.restoreAllMocks()
  })

  it('refreshes pending manuals through the single-document endpoint', async () => {
    const getDocument = vi.spyOn(api, 'getDocument').mockResolvedValue({ ...pending, status: 'ready' })
    render(
      <MemoryRouter initialEntries={['/cars/car-1']}>
        <Routes><Route path="/cars/:carId" element={<CarDetailPage />} /></Routes>
      </MemoryRouter>,
    )
    expect(await screen.findByText('pending')).toBeInTheDocument()
    expect(await screen.findByText(/≈ 37,282 mi/)).toBeInTheDocument()

    await act(async () => { await vi.advanceTimersByTimeAsync(3000) })

    expect(getDocument).toHaveBeenCalledWith('car-1', 'doc-1')
    expect(await screen.findByText('ready')).toBeInTheDocument()
    expect(screen.queryByText('Preparing this manual for search…')).not.toBeInTheDocument()
  })
})
