import { useRef, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { api, newEventId, type TelemetryInput, type TelemetryResult } from '../api'
import { describeError, useToast } from '../hooks'
import { VEHICLE_TYPES, type Direction, type JunctionSnapshot, type VehicleType } from '../types'
import { Btn } from './common'

const PREFIX: Record<VehicleType, string> = { EMERGENCY: 'EMG', TRUCK: 'TRK', FORKLIFT: 'FLT', EMPLOYEE_VEHICLE: 'EMP' }
const shortId = () => Math.random().toString(36).slice(2, 6).toUpperCase()

/** Monotonic sequence numbers so events from this console are never stale. */
function useSequence() {
  const last = useRef(0)
  return () => (last.current = Math.max(Date.now(), last.current + 1))
}

export function SimulationPanel({ snap }: { snap: JunctionSnapshot }) {
  const toast = useToast()
  const qc = useQueryClient()
  const nextSeq = useSequence()
  const [vtype, setVtype] = useState<VehicleType>('TRUCK')

  const send = useMutation({
    mutationFn: async ({ events }: { key: string; events: TelemetryInput[] }) => {
      const out: TelemetryResult[] = []
      for (const ev of events) out.push(await api.sendTelemetry(ev))
      return out
    },
    onSuccess: (res, { key }) => {
      if (key.startsWith('demo')) toast('info', 'Telemetry outcomes', res.map((r) => r.outcome).join(' → '))
      else if (res[0]?.outcome !== 'ACCEPTED') toast('info', res[0].outcome, res[0].message)
    },
    onError: (e) => toast('error', ...describeError(e)),
    onSettled: () => {
      qc.invalidateQueries({ queryKey: ['junction', snap.junction_id] })
      qc.invalidateQueries({ queryKey: ['history', snap.junction_id] })
    },
  })

  const busyKey = send.isPending ? send.variables?.key : null
  const arrive = (d: Direction, t: VehicleType) =>
    send.mutate({
      key: `arrive-${d}-${t}`,
      events: [
        {
          event_type: 'VEHICLE_ARRIVED',
          junction_id: snap.junction_id,
          vehicle_id: `${PREFIX[t]}-${shortId()}`,
          vehicle_type: t,
          direction: d,
          sequence_no: nextSeq(),
        },
      ],
    })
  const clearNext = (d: Direction) => {
    const v = snap.queues[d]?.vehicles[0]
    if (!v) return
    send.mutate({
      key: `clear-${d}`,
      events: [
        { event_type: 'VEHICLE_CLEARED', junction_id: snap.junction_id, vehicle_id: v.vehicle_id, vehicle_type: v.vehicle_type, sequence_no: nextSeq() },
      ],
    })
  }
  const outOfOrderDemo = () => {
    const d = snap.approaches[0]
    const vid = `OOO-${shortId()}`
    send.mutate({
      key: 'demo-ooo',
      events: [
        { event_type: 'VEHICLE_CLEARED', junction_id: snap.junction_id, vehicle_id: vid, vehicle_type: 'FORKLIFT', sequence_no: 2 },
        { event_type: 'VEHICLE_ARRIVED', junction_id: snap.junction_id, vehicle_id: vid, vehicle_type: 'FORKLIFT', direction: d, sequence_no: 1 },
      ],
    })
  }
  const duplicateDemo = () => {
    const ev: TelemetryInput = {
      event_id: newEventId(),
      event_type: 'VEHICLE_ARRIVED',
      junction_id: snap.junction_id,
      vehicle_id: `DUP-${shortId()}`,
      vehicle_type: 'FORKLIFT',
      direction: snap.approaches[snap.approaches.length - 1],
      sequence_no: 1,
    }
    send.mutate({ key: 'demo-dup', events: [ev, ev] })
  }

  return (
    <section className="card">
      <header className="card-head">
        <h2>Vehicle simulation</h2>
        <select value={vtype} onChange={(e) => setVtype(e.target.value as VehicleType)} aria-label="Vehicle type">
          {VEHICLE_TYPES.map((t) => (
            <option key={t} value={t}>
              {t.replace('_', ' ')}
            </option>
          ))}
        </select>
      </header>
      <div className="approach-grid">
        {snap.approaches.map((d) => {
          const count = snap.queues[d]?.count ?? 0
          return (
            <div key={d} className="approach-cell">
              <div className="approach-name">
                {d} <span className="muted">({count})</span>
              </div>
              <Btn busy={busyKey === `arrive-${d}-${vtype}`} disabled={send.isPending} onClick={() => arrive(d, vtype)}>
                + Arrive
              </Btn>
              <Btn busy={busyKey === `clear-${d}`} disabled={send.isPending || count === 0} onClick={() => clearNext(d)}>
                − Clear
              </Btn>
              <Btn
                variant="danger"
                busy={busyKey === `arrive-${d}-EMERGENCY`}
                disabled={send.isPending}
                onClick={() => arrive(d, 'EMERGENCY')}
                title="Emergency vehicle arrives: triggers preemption"
              >
                🚨 Emergency
              </Btn>
            </div>
          )
        })}
      </div>
      <div className="btn-row">
        <Btn variant="ghost" busy={busyKey === 'demo-ooo'} disabled={send.isPending} onClick={outOfOrderDemo} title="CLEARED(seq 2) then ARRIVED(seq 1)">
          Out-of-order demo
        </Btn>
        <Btn variant="ghost" busy={busyKey === 'demo-dup'} disabled={send.isPending} onClick={duplicateDemo} title="Same event_id twice">
          Duplicate event demo
        </Btn>
      </div>
    </section>
  )
}
