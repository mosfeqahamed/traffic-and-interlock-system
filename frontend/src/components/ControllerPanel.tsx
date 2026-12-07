import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from '../api'
import { describeError, useToast } from '../hooks'
import type { JunctionSnapshot, SimMode } from '../types'
import { Btn } from './common'

const SIM_MODES: { mode: SimMode; label: string; hint: string }[] = [
  { mode: 'AUTO_ACK', label: 'Auto ACK', hint: 'PLC acknowledges every command after the latency' },
  { mode: 'MANUAL_ACK', label: 'Manual', hint: 'PLC waits: answer each command with the buttons below' },
  { mode: 'AUTO_NACK', label: 'Auto NACK', hint: 'PLC refuses every command' },
  { mode: 'OFFLINE', label: 'Silent', hint: 'PLC drops commands: engine detects ACK timeout' },
]

type AckBody = Parameters<typeof api.controllerAck>[0]

export function ControllerPanel({ snap }: { snap: JunctionSnapshot }) {
  const toast = useToast()
  const qc = useQueryClient()
  const [delay, setDelay] = useState(1500)
  const sim = snap.controller.simulator
  const pending = snap.controller.pending_command
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ['junction', snap.junction_id] })
    qc.invalidateQueries({ queryKey: ['history', snap.junction_id] })
  }

  const setMode = useMutation({
    mutationFn: (mode: SimMode) => api.setSimulator(snap.junction_id, mode, sim.latency_ms),
    onError: (e) => toast('error', ...describeError(e)),
    onSettled: refresh,
  })
  const ack = useMutation({
    mutationFn: ({ body }: { key: string; body: AckBody }) => api.controllerAck(body),
    onSuccess: (r) => toast(r.applied === false ? 'info' : 'success', r.scheduled ? 'Feedback scheduled' : r.applied ? 'Feedback applied' : 'Feedback ignored', r.message),
    onError: (e) => toast('error', ...describeError(e)),
    onSettled: refresh,
  })

  const busy = (k: string) => ack.isPending && ack.variables?.key === k
  const fire = (key: string, body: Omit<AckBody, 'junction_id'>) => ack.mutate({ key, body: { junction_id: snap.junction_id, ...body } })

  const mismatch = () => {
    // Claim the opposite of what was commanded for the first released (or first) approach.
    const d = snap.approaches[0]
    const want = snap.desired_signals[d]
    fire('mismatch', { result: 'ACK', reported_signals: { [d]: want === 'RED' ? 'YELLOW' : 'RED' } })
  }

  return (
    <section className="card">
      <header className="card-head">
        <h2>Controller (PLC) simulator</h2>
      </header>
      <div className="segmented" role="radiogroup" aria-label="Simulator behaviour">
        {SIM_MODES.map((m) => (
          <button
            key={m.mode}
            role="radio"
            aria-checked={sim.mode === m.mode}
            className={sim.mode === m.mode ? 'active' : ''}
            disabled={setMode.isPending}
            title={m.hint}
            onClick={() => setMode.mutate(m.mode)}
          >
            {m.label}
          </button>
        ))}
      </div>
      <p className="muted small">{SIM_MODES.find((m) => m.mode === sim.mode)?.hint}</p>
      <div className="btn-grid">
        <Btn busy={busy('ack')} disabled={!pending || ack.isPending} onClick={() => fire('ack', { result: 'ACK', command_id: pending?.command_id })}>
          ACK pending
        </Btn>
        <Btn busy={busy('nack')} disabled={!pending || ack.isPending} onClick={() => fire('nack', { result: 'NACK', command_id: pending?.command_id })}>
          NACK pending
        </Btn>
        <Btn busy={busy('mismatch')} disabled={!pending || ack.isPending} onClick={mismatch} title="ACK but report signals that differ from desired">
          ACK w/ mismatch
        </Btn>
        <Btn variant="danger" busy={busy('offline')} disabled={ack.isPending} onClick={() => fire('offline', { result: 'OFFLINE' })}>
          Report OFFLINE
        </Btn>
      </div>
      <div className="form-row inline">
        <label>
          Delay (ms)
          <input type="number" min={0} max={60000} step={250} value={delay} onChange={(e) => setDelay(Number(e.target.value))} />
        </label>
        <Btn
          busy={busy('delayed')}
          disabled={!pending || ack.isPending}
          onClick={() => fire('delayed', { result: 'ACK', command_id: pending?.command_id, delay_ms: delay })}
          title={`Timeout is ${snap.timing.ack_timeout_s}s: a longer delay demonstrates a late, ignored ACK`}
        >
          Delayed ACK
        </Btn>
      </div>
      {!pending && sim.mode === 'AUTO_ACK' && <p className="hint">Commands are auto-acknowledged. Switch to Manual to hold them for ACK/NACK.</p>}
    </section>
  )
}
