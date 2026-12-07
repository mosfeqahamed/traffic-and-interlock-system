import { useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { ApiError, api, newEventId, type TelemetryInput } from '../api'
import type { JunctionSnapshot } from '../types'
import { Btn } from './common'

interface Row {
  label: string
  ok: boolean
  result: string
  ms: number
}

/**
 * Fires 5 requests in the same tick with Promise.allSettled. The backend's
 * per-junction actor serializes them; the outcome column shows how each one
 * was arbitrated (accepted, duplicate, rejected with 409, ...).
 */
export function StressTestPanel({ snap }: { snap: JunctionSnapshot }) {
  const qc = useQueryClient()
  const [rows, setRows] = useState<Row[] | null>(null)
  const [running, setRunning] = useState(false)

  const run = async () => {
    setRunning(true)
    setRows(null)
    const ap = snap.approaches
    const emergencyDir = ap[0]
    const truckDir = ap[ap.length - 1]
    const otherDir = ap[Math.min(2, ap.length - 1)]
    const conflictingPhase = snap.phases.find((p) => !p.directions.includes(emergencyDir))?.name ?? snap.phases[0].name
    const seq = Date.now()
    const tag = Math.random().toString(36).slice(2, 6).toUpperCase()
    const truck: TelemetryInput = {
      event_id: newEventId(),
      event_type: 'VEHICLE_ARRIVED',
      junction_id: snap.junction_id,
      vehicle_id: `TRK-${tag}`,
      vehicle_type: 'TRUCK',
      direction: truckDir,
      sequence_no: seq,
    }
    const reqs: { label: string; fn: () => Promise<unknown> }[] = [
      { label: `TRUCK arrives ${truckDir}`, fn: () => api.sendTelemetry(truck) },
      {
        label: `EMERGENCY arrives ${emergencyDir}`,
        fn: () =>
          api.sendTelemetry({ event_type: 'VEHICLE_ARRIVED', junction_id: snap.junction_id, vehicle_id: `EMG-${tag}`, vehicle_type: 'EMERGENCY', direction: emergencyDir, sequence_no: seq }),
      },
      {
        label: `MANUAL GREEN ${conflictingPhase} (stress-op)`,
        fn: () => api.command(snap.junction_id, { command_type: 'MANUAL_GREEN_REQUEST', phase: conflictingPhase, operator_id: 'stress-op', duration_s: 60 }),
      },
      {
        label: `FORKLIFT arrives ${otherDir}`,
        fn: () =>
          api.sendTelemetry({ event_type: 'VEHICLE_ARRIVED', junction_id: snap.junction_id, vehicle_id: `FLT-${tag}`, vehicle_type: 'FORKLIFT', direction: otherDir, sequence_no: seq }),
      },
      { label: 'TRUCK event again (same event_id)', fn: () => api.sendTelemetry(truck) },
    ]
    const settled = await Promise.allSettled(
      reqs.map(async (r) => {
        const t0 = performance.now()
        try {
          const v = await r.fn()
          return { v, ms: performance.now() - t0 }
        } catch (e) {
          throw { e, ms: performance.now() - t0 }
        }
      }),
    )
    const out: Row[] = settled.map((s, i) => {
      if (s.status === 'fulfilled') {
        const v = s.value.v as { outcome?: string; message?: string }
        return { label: reqs[i].label, ok: true, result: v.outcome ?? v.message ?? 'OK', ms: s.value.ms }
      }
      const { e, ms } = s.reason as { e: unknown; ms: number }
      const result = e instanceof ApiError ? `${e.status} ${e.code}` : String(e)
      return { label: reqs[i].label, ok: false, result, ms }
    })
    setRows(out)
    setRunning(false)
    qc.invalidateQueries({ queryKey: ['junction', snap.junction_id] })
    qc.invalidateQueries({ queryKey: ['history', snap.junction_id] })
  }

  return (
    <section className="card">
      <header className="card-head">
        <h2>Concurrent stress test</h2>
        <Btn variant="primary" busy={running} onClick={run}>
          ⚡ Fire 5 concurrent events
        </Btn>
      </header>
      <p className="muted small">
        Truck + Emergency + conflicting Manual override + Forklift + a duplicate, all sent at once. Expect: emergency wins, the manual request is
        rejected (409) or superseded, the duplicate is detected, and no conflicting greens ever appear.
      </p>
      {rows && (
        <table className="table compact">
          <thead>
            <tr>
              <th>Request</th>
              <th>Outcome</th>
              <th>ms</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.label}>
                <td>{r.label}</td>
                <td>
                  <span className={`pill ${r.ok ? (r.result === 'DUPLICATE' ? 'pill-info' : 'pill-ok') : 'pill-warn'}`}>{r.result}</span>
                </td>
                <td>{r.ms.toFixed(0)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  )
}
