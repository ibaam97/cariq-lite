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

describe('API client error parsing', () => {
  it('exposes the server error code and retryable flag', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({ detail: 'Describe your car issue.', code: 'off_topic', retryable: false }),
          { status: 422, headers: { 'Content-Type': 'application/json' } },
        ),
      ),
    )

    const error = await apiRequest('/conversations/x/messages').catch((caught: unknown) => caught)

    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({ status: 422, code: 'off_topic', retryable: false })
  })
})
