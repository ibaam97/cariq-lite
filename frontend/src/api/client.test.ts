import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, apiRequest, clearAccessToken, setAccessToken } from './client'

describe('API client authentication handling', () => {
  afterEach(() => {
    clearAccessToken()
  })

  it('clears the token and redirects to login on 401', async () => {
    setAccessToken('expired-token')
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ detail: 'Invalid credentials' }), {
          status: 401,
          headers: { 'Content-Type': 'application/json' },
        }),
      ),
    )

    await expect(apiRequest('/cars')).rejects.toBeInstanceOf(ApiError)

    expect(localStorage.getItem('cariq_access_token')).toBeNull()
    expect(window.location.pathname).toBe('/login')
  })
})
