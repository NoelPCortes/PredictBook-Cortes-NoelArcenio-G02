import { clearTokens, readTokens, writeTokens } from './authStorage'

export class ApiError extends Error {
  status: number
  fields: Record<string, unknown>
  constructor(status: number, fields: Record<string, unknown>) {
    super('API request failed')
    this.status = status
    this.fields = fields
  }
}

let refreshRequest: Promise<void> | null = null
const REQUEST_TIMEOUT = 90_000
const SLOW_REQUEST_DELAY = 8_000
const slowRequests = new Map<string, number>()
const slowRequestListeners = new Set<() => void>()

export function subscribeToSlowRequests(listener: () => void) {
  slowRequestListeners.add(listener)
  return () => { slowRequestListeners.delete(listener) }
}

export function hasSlowRequests(pathname: string) {
  return slowRequests.has(pathname)
}

function trackSlowRequest<T>(request: Promise<T>): Promise<T> {
  const pathname = window.location.pathname
  let isSlow = false
  const timer = setTimeout(() => {
    isSlow = true
    slowRequests.set(pathname, (slowRequests.get(pathname) ?? 0) + 1)
    slowRequestListeners.forEach(listener => listener())
  }, SLOW_REQUEST_DELAY)
  const finish = () => {
    clearTimeout(timer)
    if (!isSlow) return
    const remaining = (slowRequests.get(pathname) ?? 0) - 1
    if (remaining > 0) slowRequests.set(pathname, remaining)
    else slowRequests.delete(pathname)
    slowRequestListeners.forEach(listener => listener())
  }
  void request.then(finish, finish)
  return request
}

function url(path: string) {
  const baseUrl = (import.meta.env.VITE_API_URL as string | undefined)?.replace(/\/$/, '')
  if (!baseUrl) throw new Error('VITE_API_URL is not configured.')
  return `${baseUrl}${path}`
}

function expireSession() {
  clearTokens()
  window.dispatchEvent(new Event('auth:expired'))
}

async function fetchJson(path: string, options: RequestInit) {
  const timeout = new AbortController()
  const signal = options.signal
    ? AbortSignal.any([options.signal, timeout.signal])
    : timeout.signal
  const timer = setTimeout(() => {
    timeout.abort(new DOMException('The API request timed out.', 'TimeoutError'))
  }, REQUEST_TIMEOUT)
  try {
    const response = await fetch(url(path), { ...options, signal })
    const body: unknown = await response.json().catch(() => {
      signal.throwIfAborted()
      return {}
    })
    return { response, body }
  } finally {
    clearTimeout(timer)
  }
}

async function refreshTokens() {
  const previous = readTokens()
  if (!previous) throw new Error('No refresh token.')
  const { response, body: tokens } = await fetchJson('/api/accounts/token/refresh/', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ refresh: previous.refresh }),
  })
  if (!response.ok) throw new Error('Refresh failed.')
  if (!tokens || typeof tokens !== 'object' || !('access' in tokens) || !('refresh' in tokens)
    || typeof tokens.access !== 'string' || typeof tokens.refresh !== 'string') {
    throw new Error('Invalid refresh response.')
  }
  // A response arriving after sign-out must not restore the session.
  if (readTokens()?.refresh !== previous.refresh) throw new Error('Session changed.')
  writeTokens({ access: tokens.access, refresh: tokens.refresh })
}

async function requestOnce<T>(path: string, requestOptions: RequestInit | (() => RequestInit) = {}, isPublic = false): Promise<T> {
  async function send() {
    const options = typeof requestOptions === 'function' ? requestOptions() : requestOptions
    const headers = new Headers(options.headers)
    if (options.body) headers.set('Content-Type', 'application/json')
    const access = readTokens()?.access
    if (access && !isPublic) headers.set('Authorization', `Bearer ${access}`)
    return fetchJson(path, { ...options, headers })
  }
  const originalAccess = readTokens()?.access
  let result = await send()
  if (result.response.status === 401 && !isPublic) {
    try {
      if (readTokens()?.access === originalAccess) {
        refreshRequest ??= refreshTokens().finally(() => { refreshRequest = null })
        await refreshRequest
      }
      result = await send()
      if (result.response.status === 401) expireSession()
    } catch {
      expireSession()
      throw new ApiError(401, { detail: 'Please sign in again.' })
    }
  }
  const { response, body } = result
  if (!response.ok) {
    throw new ApiError(response.status, body && typeof body === 'object' ? body as Record<string, unknown> : {})
  }
  return body as T
}

export function fieldMessage(value: unknown): string | undefined {
  if (typeof value === 'string') return value
  if (Array.isArray(value)) return value.filter(item => typeof item === 'string').join(' ') || undefined
  return undefined
}


const pendingReads = new Map<string, Promise<unknown>>()
export function apiRequest<T>(path: string, options: RequestInit | (() => RequestInit) = {}, isPublic = false): Promise<T> {
  if (typeof options === 'function' || (options.method && options.method !== 'GET') || options.signal || options.headers) {
    return trackSlowRequest(requestOnce<T>(path, options, isPublic))
  }
  const key = `${isPublic}/${readTokens()?.access ?? ''}/${path}`
  const existing = pendingReads.get(key)
  if (existing) return trackSlowRequest(existing as Promise<T>)
  const request = requestOnce<T>(path, options, isPublic).finally(() => { pendingReads.delete(key) })
  pendingReads.set(key, request)
  return trackSlowRequest(request)
}
