import { useState } from 'react'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { api, type HistoryFilters } from '../api'
import { DIRECTIONS, MODES, type AuditItem } from '../types'
import { describeError } from '../hooks'
import { ModeBadge, Spinner } from './common'

function tone(t: string) {
  if (/FAULT|FAIL|OFFLINE|NACK|TIMEOUT|MISMATCH|VIOLATION|REJECTED/.test(t)) return 'danger'
  if (/EMERGENCY/.test(t)) return 'warn'
  if (/MANUAL|COMMAND|RETURN/.test(t)) return 'info'
  if (/SIGNAL|ACK/.test(t)) return 'ok'
  return 'muted'
}

function summary(item: AuditItem): string {
  const d = item.details
  const pick = ['reason', 'stage', 'command_id', 'vehicle_id', 'vehicle_type', 'operator_id', 'code', 'message', 'from', 'to', 'fault', 'queue_count', 'outcome']
  return pick
    .filter((k) => d[k] !== undefined && d[k] !== null && d[k] !== '')
    .map((k) => `${k}=${typeof d[k] === 'object' ? JSON.stringify(d[k]) : String(d[k])}`)
    .join('  ')
}

const fmtTime = (t: number) => {
  const d = new Date(t * 1000)
  return `${d.toLocaleTimeString([], { hour12: false })}.${String(d.getMilliseconds()).padStart(3, '0')}`
}

export function AuditLog({ junctionId }: { junctionId: string }) {
  const [filters, setFilters] = useState<HistoryFilters>({ limit: 100 })
  const [live, setLive] = useState(true)
  const [expanded, setExpanded] = useState<number | null>(null)

  const types = useQuery({ queryKey: ['history-types', junctionId], queryFn: () => api.eventTypes(junctionId), refetchInterval: 10_000 })
  const q = useQuery({
    queryKey: ['history', junctionId, filters],
    queryFn: () => api.history(junctionId, filters),
    refetchInterval: live ? 2000 : false,
    placeholderData: keepPreviousData,
  })
  const set = (k: keyof HistoryFilters) => (e: React.ChangeEvent<HTMLSelectElement>) =>
    setFilters((f) => ({ ...f, [k]: e.target.value || undefined }))

  return (
    <section className="card audit">
      <header className="card-head">
        <h2>Audit log {q.isFetching && <Spinner />}</h2>
        <div className="filters">
          <select value={filters.event_type ?? ''} onChange={set('event_type')} aria-label="Event type">
            <option value="">All event types</option>
            {(types.data ?? []).map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </select>
          <select value={filters.direction ?? ''} onChange={set('direction')} aria-label="Direction">
            <option value="">All directions</option>
            {DIRECTIONS.map((d) => (
              <option key={d}>{d}</option>
            ))}
          </select>
          <select value={filters.mode ?? ''} onChange={set('mode')} aria-label="Mode">
            <option value="">All modes</option>
            {MODES.map((m) => (
              <option key={m}>{m}</option>
            ))}
          </select>
          <select
            value={filters.limit}
            onChange={(e) => setFilters((f) => ({ ...f, limit: Number(e.target.value) }))}
            aria-label="Rows"
          >
            {[50, 100, 200, 500].map((n) => (
              <option key={n} value={n}>
                {n} rows
              </option>
            ))}
          </select>
          <label className="check">
            <input type="checkbox" checked={live} onChange={(e) => setLive(e.target.checked)} /> live
          </label>
        </div>
      </header>
      {q.isError && <div className="alert alert-danger">{describeError(q.error).join(': ')}</div>}
      {q.isLoading ? (
        <div className="loading">
          <Spinner /> Loading audit log…
        </div>
      ) : (
        <div className="table-scroll">
          <table className="table compact">
            <thead>
              <tr>
                <th>#</th>
                <th>Time</th>
                <th>Event</th>
                <th>Mode</th>
                <th>Dir / phase</th>
                <th>Details</th>
              </tr>
            </thead>
            <tbody>
              {q.data?.items.length === 0 && (
                <tr>
                  <td colSpan={6} className="muted">
                    No entries match these filters.
                  </td>
                </tr>
              )}
              {q.data?.items.map((i) => (
                <tr key={i.id} onClick={() => setExpanded(expanded === i.id ? null : i.id)} className="clickable">
                  <td className="muted">{i.id}</td>
                  <td className="mono">{fmtTime(i.at)}</td>
                  <td>
                    <span className={`pill pill-${tone(i.event_type)}`}>{i.event_type}</span>
                  </td>
                  <td>
                    <ModeBadge mode={i.mode} />
                  </td>
                  <td>{[i.phase, i.directions.map((d) => d[0]).join('')].filter(Boolean).join(' · ')}</td>
                  <td className="details">
                    {expanded === i.id ? <pre>{JSON.stringify(i.details, null, 2)}</pre> : <span className="mono small">{summary(i)}</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}
