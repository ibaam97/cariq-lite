import { ApiError, toErrorMessage } from '../api/client'

const GATEWAY_STATUSES = new Set([502, 503, 504])

export function describeTurnFailure(caught: unknown): {
  message: string
  kind: 'error' | 'notice'
  retryable: boolean
} {
  if (!(caught instanceof ApiError)) {
    return { message: 'Something went wrong.', kind: 'error', retryable: true }
  }
  if (caught.code === 'off_topic') {
    return { message: caught.detail, kind: 'notice', retryable: false }
  }
  if (caught.code !== null) {
    return { message: caught.detail, kind: 'error', retryable: caught.retryable }
  }
  // No error code: a request-validation error or a gateway/proxy failure.
  const retryable = caught.retryable || GATEWAY_STATUSES.has(caught.status)
  return {
    message: retryable ? 'Something went wrong.' : toErrorMessage(caught),
    kind: 'error',
    retryable,
  }
}
