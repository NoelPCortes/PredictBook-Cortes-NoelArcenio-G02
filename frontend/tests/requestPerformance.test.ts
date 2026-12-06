// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { apiRequest } from '../src/api/client'

afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); vi.unstubAllEnvs() })

it('shares concurrent identical reads without caching a later response', async () => {
  vi.stubEnv('VITE_API_URL', 'https://api.example.test')
  let finish: (response: Response) => void = () => {}
  const fetchMock = vi.fn().mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
    .mockResolvedValueOnce(new Response('{"value":2}'))
  vi.stubGlobal('fetch', fetchMock)
  const first = apiRequest('/api/flights/')
  const second = apiRequest('/api/flights/')
  expect(fetchMock).toHaveBeenCalledTimes(1)
  finish(new Response('{"value":1}'))
  expect(await first).toEqual(await second)
  expect(await apiRequest('/api/flights/')).toEqual({ value: 2 })
  expect(fetchMock).toHaveBeenCalledTimes(2)
})

it('allows a cold-start read to finish after a minute and permits a retry', async () => {
  vi.useFakeTimers(); vi.stubEnv('VITE_API_URL', 'https://api.example.test')
  const fetchMock = vi.fn().mockImplementationOnce(() => new Promise(resolve => setTimeout(() => resolve(new Response('[]')), 65_000)))
    .mockRejectedValueOnce(new Error('Offline')).mockResolvedValueOnce(new Response('[]'))
  vi.stubGlobal('fetch', fetchMock)
  const slow = apiRequest('/api/flights/')
  await vi.advanceTimersByTimeAsync(65_000)
  expect(await slow).toEqual([])
  await expect(apiRequest('/api/flights/')).rejects.toThrow('Offline')
  expect(await apiRequest('/api/flights/')).toEqual([])
})

it('aborts a stalled read at 90 seconds and lets the same request be retried', async () => {
  vi.useFakeTimers()
  vi.stubEnv('VITE_API_URL', 'https://api.example.test/')
  const fetchMock = vi.fn<typeof fetch>()
    .mockImplementationOnce((_, options) => new Promise((_, reject) => {
      const signal = options!.signal!
      signal.addEventListener('abort', () => reject(signal.reason), { once: true })
    }))
    .mockResolvedValueOnce(new Response('[]'))
  vi.stubGlobal('fetch', fetchMock)

  const request = apiRequest('/api/flights/')
  const timedOut = expect(request).rejects.toMatchObject({ name: 'TimeoutError' })
  const [url, options] = fetchMock.mock.calls[0]
  expect(url).toBe('https://api.example.test/api/flights/')
  await vi.advanceTimersByTimeAsync(89_999)
  expect(options?.signal?.aborted).toBe(false)
  await vi.advanceTimersByTimeAsync(1)
  await timedOut
  expect(await apiRequest('/api/flights/')).toEqual([])
})

it('requires VITE_API_URL before sending a request', async () => {
  vi.stubEnv('VITE_API_URL', '')
  const fetchMock = vi.fn<typeof fetch>()
  vi.stubGlobal('fetch', fetchMock)

  await expect(apiRequest('/api/flights/')).rejects.toThrow('VITE_API_URL is not configured.')
  expect(fetchMock).not.toHaveBeenCalled()
})
