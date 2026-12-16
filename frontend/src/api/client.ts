import type { components } from './schema'

export type TokenResponse = components['schemas']['TokenResponse']
export type Car = components['schemas']['CarResponse']
export type CarCreate = components['schemas']['CarCreate']
export type Document = components['schemas']['DocumentResponse']
export type ConversationCreated = components['schemas']['ConversationCreateResponse']
export type Conversation = components['schemas']['ConversationResponse']
export type Message = components['schemas']['MessageResponse']
export type Diagnosis = components['schemas']['DiagnosisResult']
export type ImageExtraction = components['schemas']['ImageExtraction']
export type QuestionTurn = components['schemas']['QuestionResponse']
export type DiagnosisTurn = components['schemas']['DiagnosisTurnResponse']
export type BlockedTurn = components['schemas']['BlockedTurnResponse']
export type TurnResponse = QuestionTurn | DiagnosisTurn | BlockedTurn
export type ErrorCode = components['schemas']['ErrorCode']
export type UserPreferences = components['schemas']['PreferencesResponse']
export type UserPreferencesUpdate = components['schemas']['PreferencesUpdate']

const TOKEN_KEY = 'cariq_access_token'
let memoryToken: string | null = null

export class ApiError extends Error {
  public readonly status: number
  public readonly detail: string
  public readonly retryable: boolean
  /** Stable server error code; null for validation errors and non-API failures. */
  public readonly code: ErrorCode | null

  constructor(
    status: number,
    detail: string,
    retryable: boolean,
    code: ErrorCode | null = null,
  ) {
    super(detail)
    this.status = status
    this.detail = detail
    this.retryable = retryable
    this.code = code
    this.name = 'ApiError'
  }
}

export function getAccessToken(): string | null {
  try {
    const stored = window.localStorage.getItem(TOKEN_KEY)
    if (stored) {
      memoryToken = stored
      return stored
    }
  } catch {
    return memoryToken
  }
  return memoryToken
}

export function setAccessToken(token: string): void {
  memoryToken = token
  try {
    window.localStorage.setItem(TOKEN_KEY, token)
  } catch {
    // Keep the session usable when browser storage is disabled.
  }
}

export function clearAccessToken(): void {
  memoryToken = null
  try {
    window.localStorage.removeItem(TOKEN_KEY)
  } catch {
    // The in-memory token is already cleared.
  }
}

function errorDetail(value: unknown, fallback: string): string {
  if (typeof value === 'string') return value
  if (Array.isArray(value)) {
    return value
      .map((item) => {
        if (typeof item === 'object' && item !== null && 'msg' in item && typeof item.msg === 'string') {
          return item.msg
        }
        return String(item)
      })
      .join('; ')
  }
  return fallback
}

function redirectToLogin(): void {
  if (window.location.pathname === '/login') return
  window.history.replaceState(null, '', '/login')
  window.dispatchEvent(new PopStateEvent('popstate'))
}

export async function apiRequest<T>(
  path: string,
  init: RequestInit = {},
): Promise<T> {
  const headers = new Headers(init.headers)
  headers.set('Accept', 'application/json')
  const token = getAccessToken()
  if (token) headers.set('Authorization', `Bearer ${token}`)

  if (init.body && !(init.body instanceof FormData)) {
    headers.set('Content-Type', 'application/json')
  }

  const response = await fetch(`/api${path}`, { ...init, headers })
  if (response.status === 401) {
    clearAccessToken()
    redirectToLogin()
  }

  if (!response.ok) {
    let payload: unknown
    try {
      payload = await response.json()
    } catch {
      payload = null
    }
    const errorPayload =
      typeof payload === 'object' && payload !== null
        ? (payload as { detail?: unknown; retryable?: unknown; code?: unknown })
        : {}
    throw new ApiError(
      response.status,
      errorDetail(errorPayload.detail, response.statusText || 'Request failed'),
      errorPayload.retryable === true,
      typeof errorPayload.code === 'string' ? (errorPayload.code as ErrorCode) : null,
    )
  }

  if (response.status === 204) return undefined as T
  return (await response.json()) as T
}

function jsonBody(value: unknown): string {
  return JSON.stringify(value)
}

export const api = {
  register(email: string, password: string): Promise<TokenResponse> {
    return apiRequest('/auth/register', {
      method: 'POST',
      body: jsonBody({ email, password }),
    })
  },
  login(email: string, password: string): Promise<TokenResponse> {
    return apiRequest('/auth/login', {
      method: 'POST',
      body: jsonBody({ email, password }),
    })
  },
  getPreferences(): Promise<UserPreferences> {
    return apiRequest('/me/preferences')
  },
  updatePreferences(data: UserPreferencesUpdate): Promise<UserPreferences> {
    return apiRequest('/me/preferences', {
      method: 'PUT',
      body: jsonBody(data),
    })
  },
  forgetPreferences(): Promise<UserPreferences> {
    return apiRequest('/me/preferences/forget', { method: 'POST' })
  },
  getCars(): Promise<Car[]> {
    return apiRequest('/cars')
  },
  getCar(carId: string): Promise<Car> {
    return apiRequest(`/cars/${encodeURIComponent(carId)}`)
  },
  createCar(data: CarCreate): Promise<Car> {
    return apiRequest('/cars', { method: 'POST', body: jsonBody(data) })
  },
  getDocuments(carId: string): Promise<Document[]> {
    return apiRequest(`/cars/${encodeURIComponent(carId)}/documents`)
  },
  getDocument(carId: string, documentId: string): Promise<Document> {
    return apiRequest(
      `/cars/${encodeURIComponent(carId)}/documents/${encodeURIComponent(documentId)}`,
    )
  },
  uploadDocument(carId: string, file: File): Promise<Document> {
    const body = new FormData()
    body.append('file', file)
    return apiRequest(`/cars/${encodeURIComponent(carId)}/documents`, {
      method: 'POST',
      body,
    })
  },
  replaceDocument(carId: string, documentId: string, file: File): Promise<Document> {
    const body = new FormData()
    body.append('file', file)
    return apiRequest(
      `/cars/${encodeURIComponent(carId)}/documents/${encodeURIComponent(documentId)}`,
      { method: 'PUT', body },
    )
  },
  deleteDocument(carId: string, documentId: string): Promise<void> {
    return apiRequest(
      `/cars/${encodeURIComponent(carId)}/documents/${encodeURIComponent(documentId)}`,
      { method: 'DELETE' },
    )
  },
  createConversation(carId: string): Promise<ConversationCreated> {
    return apiRequest(`/cars/${encodeURIComponent(carId)}/conversations`, {
      method: 'POST',
    })
  },
  getConversation(conversationId: string): Promise<Conversation> {
    return apiRequest(`/conversations/${encodeURIComponent(conversationId)}`)
  },
  sendMessage(
    conversationId: string,
    content: string,
    image: File | null,
  ): Promise<TurnResponse> {
    const body = new FormData()
    body.append('content', content)
    if (image) body.append('image', image)
    return apiRequest(
      `/conversations/${encodeURIComponent(conversationId)}/messages`,
      { method: 'POST', body },
    )
  },
}

export function toErrorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.detail
  if (error instanceof Error) return error.message
  return 'An unexpected error occurred.'
}
