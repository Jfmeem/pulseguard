import { useEffect, useState } from 'react'

export class ApiError extends Error {
  constructor(status, message) {
    super(message)
    this.status = status
  }
}

export async function request(path, { token, method = 'GET', json, form, signal } = {}) {
  const headers = { Accept: 'application/json' }
  if (token) headers.Authorization = `Bearer ${token}`
  if (json !== undefined) headers['Content-Type'] = 'application/json'

  let response
  try {
    response = await fetch(`/api${path}`, {
      method,
      headers,
      body: json === undefined ? form : JSON.stringify(json),
      signal,
    })
  } catch (error) {
    if (error.name === 'AbortError') throw error
    throw new ApiError(0, 'Could not reach PulseGuard. Check that the backend is running on port 8000.')
  }

  const data = await response.json().catch(() => null)
  if (!response.ok || data === null) {
    const detail = typeof data?.detail === 'string' ? data.detail : data?.detail?.[0]?.msg
    const fallback = response.status >= 500 || data === null
      ? 'PulseGuard could not complete the request. Check the backend terminal and try again.'
      : `Request failed (${response.status}).`
    throw new ApiError(response.status, detail || fallback)
  }
  return data
}

export function useApiData(api, path, revision = 0) {
  const [state, setState] = useState({ api: null, path: null, data: null, error: null, loading: false })

  useEffect(() => {
    if (!path) return undefined
    const controller = new AbortController()
    setState((old) => ({ api, path, data: old.path === path && old.api === api ? old.data : null, error: null, loading: true }))
    api(path, { signal: controller.signal }).then(
      (data) => {
        if (!controller.signal.aborted) setState({ api, path, data, error: null, loading: false })
      },
      (error) => {
        if (!controller.signal.aborted) setState((old) => ({ ...old, error: error.message, loading: false }))
      },
    )
    return () => controller.abort()
  }, [api, path, revision])

  return path && state.path === path && state.api === api ? state : { data: null, error: null, loading: Boolean(path) }
}
