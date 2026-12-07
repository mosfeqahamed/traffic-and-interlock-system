import type { AuditItem, Direction, JunctionSnapshot, JunctionSummary, SimMode, VehicleType } from './types'

/**
 * Empty in development (Vite proxies /api). On Render the console is a separate
 * static site and VITE_API_BASE is the API service's host, which Render provides
 * without a scheme, so https:// is added.
 */
function resolveApiBase(raw: string | undefined): string {
  const v = (raw ?? '').trim().replace(/\/+$/, '')
  if (!v) return ''
  if (/^https?:\/\//.test(v)) return v
  if (/^(localhost|127\.0\.0\.1)(:|$)/.test(v)) return `http://${v}`
  // Render's fromService `host` is the bare service name (e.g. "my-api-abcd"):
  // its public address is <name>.onrender.com.
  return v.includes('.') ? `https://${v}` : `https://${v}.onrender.com`
}

export const API_BASE: string = resolveApiBase(import.meta.env.VITE_API_BASE)

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public details?: unknown,
  ) {
    super(message)
  }
  get offline() {
    return this.status === 0 || this.status === 502 || this.status === 503 || this.status === 504
  }
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  let res: Response
  try {
    res = await fetch(`${API_BASE}/api${path}`, {
      method,
      headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch {
    throw new ApiError(0, 'BACKEND_OFFLINE', 'Backend unreachable. Is the API server running?')
  }
  const data = await res.json().catch(() => null)
  if (!res.ok) {
    const err = data?.error
    // The API always answers with an {"error": ...} envelope. A bare 5xx comes from
    // the dev proxy / gateway, meaning the backend itself is unreachable.
    if (res.status >= 500 && !err) throw new ApiError(0, 'BACKEND_OFFLINE', 'Backend unreachable (proxy/gateway error).')
    throw new ApiError(res.status, err?.code ?? `HTTP_${res.status}`, err?.message ?? res.statusText, err?.details)
  }
  return data as T
}

export interface TelemetryInput {
  event_id?: string
  event_type: 'VEHICLE_ARRIVED' | 'VEHICLE_CLEARED'
  junction_id: string
  vehicle_id: string
  vehicle_type: VehicleType
  direction?: Direction
  sequence_no: number
}

export interface TelemetryResult {
  event_id: string
  outcome: 'ACCEPTED' | 'DUPLICATE' | 'STALE' | 'IGNORED'
  message: string
}

export interface CommandResult {
  accepted: boolean
  message: string
  mode: string
}

export interface HistoryFilters {
  event_type?: string
  direction?: string
  mode?: string
  limit?: number
}

export const newEventId = () => crypto.randomUUID()

export const api = {
  listJunctions: () => request<JunctionSummary[]>('GET', '/junctions'),
  getJunction: (id: string) => request<JunctionSnapshot>('GET', `/junctions/${encodeURIComponent(id)}`),
  createJunction: (body: unknown) => request<JunctionSnapshot>('POST', '/junctions', body),

  sendTelemetry: (ev: TelemetryInput) =>
    request<TelemetryResult>('POST', '/telemetry/events', {
      ...ev,
      event_id: ev.event_id ?? newEventId(),
      timestamp: new Date().toISOString(),
    }),

  command: (
    junctionId: string,
    body: { command_type: 'MANUAL_GREEN_REQUEST' | 'RETURN_TO_AUTOMATIC'; operator_id: string; phase?: string; duration_s?: number; command_id?: string },
  ) => request<CommandResult>('POST', `/junctions/${encodeURIComponent(junctionId)}/commands`, body),

  controllerAck: (body: {
    junction_id: string
    result: 'ACK' | 'NACK' | 'OFFLINE'
    command_id?: string
    delay_ms?: number
    reported_signals?: Partial<Record<Direction, string>>
  }) =>
    request<{ junction_id: string; scheduled: boolean; applied: boolean | null; command_id: string | null; message: string }>(
      'POST',
      '/controller/ack',
      body,
    ),

  setSimulator: (junctionId: string, mode: SimMode, latency_ms: number) =>
    request<{ mode: SimMode; latency_ms: number }>('PUT', `/controller/${encodeURIComponent(junctionId)}/behavior`, { mode, latency_ms }),

  history: (junctionId: string, f: HistoryFilters) => {
    const p = new URLSearchParams()
    if (f.event_type) p.set('event_type', f.event_type)
    if (f.direction) p.set('direction', f.direction)
    if (f.mode) p.set('mode', f.mode)
    p.set('limit', String(f.limit ?? 100))
    return request<{ items: AuditItem[]; next_before_id: number | null }>('GET', `/junctions/${encodeURIComponent(junctionId)}/history?${p}`)
  },
  eventTypes: (junctionId: string) => request<string[]>('GET', `/junctions/${encodeURIComponent(junctionId)}/history/event-types`),
}
