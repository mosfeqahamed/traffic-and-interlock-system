import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { API_BASE, ApiError, api } from './api'
import type { JunctionSnapshot } from './types'

export type StreamStatus = 'connecting' | 'live' | 'polling'

/**
 * Live junction state. Primary channel: Server-Sent Events pushing a snapshot on
 * every change. If the stream drops, TanStack Query falls back to 1s polling
 * until EventSource reconnects on its own.
 */
export function useJunctionLive(junctionId: string | null) {
  const qc = useQueryClient()
  const [stream, setStream] = useState<StreamStatus>('connecting')

  useEffect(() => {
    if (!junctionId) return
    setStream('connecting')
    const es = new EventSource(`${API_BASE}/api/junctions/${encodeURIComponent(junctionId)}/stream`)
    es.addEventListener('snapshot', (e) => {
      qc.setQueryData(['junction', junctionId], JSON.parse((e as MessageEvent).data) as JunctionSnapshot)
      setStream('live')
    })
    es.onerror = () => setStream('polling')
    return () => es.close()
  }, [junctionId, qc])

  const query = useQuery({
    queryKey: ['junction', junctionId],
    queryFn: () => api.getJunction(junctionId!),
    enabled: !!junctionId,
    refetchInterval: stream === 'live' ? false : 1000,
    retry: (count, err) => !(err instanceof ApiError && err.status === 404) && count < 2,
  })
  return { ...query, stream }
}

// ---- toasts -------------------------------------------------------------------
export type ToastKind = 'error' | 'success' | 'info'
interface Toast {
  id: number
  kind: ToastKind
  title: string
  message?: string
}
const ToastCtx = createContext<(kind: ToastKind, title: string, message?: string) => void>(() => {})

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([])
  const nextId = useRef(1)
  const push = useCallback((kind: ToastKind, title: string, message?: string) => {
    const id = nextId.current++
    setToasts((t) => [...t.slice(-4), { id, kind, title, message }])
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), kind === 'error' ? 7000 : 3500)
  }, [])
  return (
    <ToastCtx.Provider value={push}>
      {children}
      <div className="toasts" role="status" aria-live="polite">
        {toasts.map((t) => (
          <div key={t.id} className={`toast toast-${t.kind}`} onClick={() => setToasts((x) => x.filter((y) => y.id !== t.id))}>
            <strong>{t.title}</strong>
            {t.message && <div>{t.message}</div>}
          </div>
        ))}
      </div>
    </ToastCtx.Provider>
  )
}

export const useToast = () => useContext(ToastCtx)

export function describeError(err: unknown): [string, string] {
  if (err instanceof ApiError) return [err.offline ? 'Backend offline' : `Rejected: ${err.code}`, err.message]
  return ['Unexpected error', String(err)]
}

/** Seconds counter that keeps ticking between snapshots for smooth countdowns. */
export function useNow(intervalMs = 250) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), intervalMs)
    return () => clearInterval(t)
  }, [intervalMs])
  return now
}
