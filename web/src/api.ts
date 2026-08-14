export class ApiError extends Error {
  status: number
  code: string
  details: Record<string, unknown>

  constructor(status: number, code: string, message: string, details = {}) {
    super(message)
    this.status = status
    this.code = code
    this.details = details
  }
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const isFormData = init?.body instanceof FormData
  const response = await fetch(`/api/v1${path}`, {
    ...init,
    headers: {
      ...(init?.body && !isFormData ? { "Content-Type": "application/json" } : {}),
      ...init?.headers,
    },
  })
  const body = await response.json().catch(() => ({}))
  if (!response.ok) {
    const error = body.error ?? {}
    throw new ApiError(
      response.status,
      error.code ?? "request_failed",
      error.message ?? `Request failed (${response.status})`,
      error.details ?? {},
    )
  }
  return body as T
}

export async function apiText(path: string, init?: RequestInit): Promise<string> {
  const response = await fetch(`/api/v1${path}`, init)
  const body = await response.text()
  if (!response.ok) {
    throw new ApiError(response.status, "request_failed", body || `Request failed (${response.status})`)
  }
  return body
}

export const jsonBody = (value: unknown): Pick<RequestInit, "body"> => ({
  body: JSON.stringify(value),
})
