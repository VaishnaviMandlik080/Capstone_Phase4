import type { Alert, Device, DeviceCreate, DeviceStatus } from './types'

const API_BASE_URL = (
  import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000'
).replace(/\/+$/, '')

export const API_DOCS_URL = `${API_BASE_URL}/docs`

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    credentials: 'include',
    headers: {
      ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
      ...init?.headers,
    },
  })

  if (!response.ok) {
    let message = `Request failed with status ${response.status}`
    try {
      const body: unknown = await response.json()
      if (
        typeof body === 'object' &&
        body !== null &&
        'detail' in body &&
        typeof body.detail === 'string'
      ) {
        message = body.detail
      }
    } catch {
      // Keep the HTTP status message when the server does not return JSON.
    }
    throw new Error(message)
  }

  return response.json() as Promise<T>
}

export function apiGet<T>(path: string): Promise<T> {
  return request<T>(path)
}

export function getDevices(): Promise<Device[]> {
  return apiGet<Device[]>('/devices')
}

export function getAlerts(): Promise<Alert[]> {
  return apiGet<Alert[]>('/alerts')
}

export function getHealth(): Promise<{ status: string }> {
  return apiGet<{ status: string }>('/health')
}

export function registerDevice(device: DeviceCreate): Promise<Device> {
  return request<Device>('/devices', {
    method: 'POST',
    body: JSON.stringify(device),
  })
}

export function updateDeviceStatus(
  deviceId: string,
  status: DeviceStatus,
): Promise<Device> {
  return request<Device>(`/devices/${encodeURIComponent(deviceId)}/status`, {
    method: 'PATCH',
    body: JSON.stringify({ status }),
  })
}
