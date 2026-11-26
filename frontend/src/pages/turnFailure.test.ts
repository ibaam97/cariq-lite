import { describe, expect, it } from 'vitest'
import { ApiError } from '../api/client'
import { describeTurnFailure } from './turnFailure'

describe('describeTurnFailure', () => {
  it('shows an off-topic redirect as a non-retryable notice', () => {
    const error = new ApiError(422, 'Please describe your car issue.', false, 'off_topic')

    expect(describeTurnFailure(error)).toEqual({
      message: 'Please describe your car issue.',
      kind: 'notice',
      retryable: false,
    })
  })

  it('uses the server retryable flag and detail for coded errors', () => {
    const failed = new ApiError(503, 'Could not produce a valid diagnosis.', true, 'diagnosis_failed')
    const limit = new ApiError(409, 'At most 3 images.', false, 'image_limit_reached')

    expect(describeTurnFailure(failed)).toEqual({
      message: 'Could not produce a valid diagnosis.',
      kind: 'error',
      retryable: true,
    })
    expect(describeTurnFailure(limit)).toMatchObject({ kind: 'error', retryable: false })
  })

  it('treats uncoded gateway failures as retryable and validation errors as final', () => {
    expect(describeTurnFailure(new ApiError(504, 'Gateway Timeout', false))).toMatchObject({
      message: 'Something went wrong.',
      retryable: true,
    })
    expect(describeTurnFailure(new ApiError(422, 'content: too long', false))).toMatchObject({
      message: 'content: too long',
      retryable: false,
    })
  })
})
