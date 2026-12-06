// Thin fetch wrapper for the PsyCortex JSON API (psycortex/interface/api/*.py, mounted under
// /api by psycortex/main.py). Deliberately not axios: the API surface is small and fetch +
// this ~60-line wrapper covers everything it needs (auth header, JSON parsing, typed errors).

import { getAuthHeader } from "../auth/authStorage"

export class ApiError extends Error {
  status: number
  body: unknown

  constructor(status: number, message: string, body: unknown) {
    super(message)
    this.status = status
    this.body = body
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const authHeader = getAuthHeader()
  const response = await fetch(`/api${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(authHeader ? { Authorization: authHeader } : {}),
      ...init?.headers,
    },
  })

  if (!response.ok) {
    let body: unknown = null
    try {
      body = await response.json()
    } catch {
      // Non-JSON error body (e.g. a raw 401 from BasicAuthMiddleware); fall through with null.
    }
    const detail = (body as { detail?: string })?.detail
    throw new ApiError(response.status, detail ?? response.statusText, body)
  }

  if (response.status === 204) return undefined as T
  return (await response.json()) as T
}

export const api = {
  get: <T>(path: string) => request<T>(path, { method: "GET" }),
  post: <T>(path: string, body?: unknown) =>
    request<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) }),
  patch: <T>(path: string, body?: unknown) =>
    request<T>(path, { method: "PATCH", body: body === undefined ? undefined : JSON.stringify(body) }),
  put: <T>(path: string, body?: unknown) =>
    request<T>(path, { method: "PUT", body: body === undefined ? undefined : JSON.stringify(body) }),
}

/** Absolute path to a document's rendered file: a plain download link, not a JSON call. */
export function documentDownloadUrl(slug: string, documentId: number, format: string): string {
  return `/projects/${encodeURIComponent(slug)}/documents/${documentId}/download?format=${encodeURIComponent(format)}`
}
