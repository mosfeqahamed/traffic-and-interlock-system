import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from '../api'
import { describeError, useToast } from '../hooks'
import type { JunctionSnapshot } from '../types'
import { Btn } from './common'

type CommandBody = Parameters<typeof api.command>[1]

function loadOperator() {
  try {
    return localStorage.getItem('operator_id') || 'operator-1'
  } catch {
    return 'operator-1'
  }
}

export function OperatorPanel({ snap }: { snap: JunctionSnapshot }) {
  const toast = useToast()
  const qc = useQueryClient()
  const [operator, setOperator] = useState(loadOperator)
  const [duration, setDuration] = useState(120)

  const m = useMutation({
    mutationFn: (body: CommandBody) => api.command(snap.junction_id, body),
    onSuccess: (r) => toast('success', 'Command accepted', r.message),
    onError: (e) => toast('error', ...describeError(e)),
    onSettled: () => {
      qc.invalidateQueries({ queryKey: ['junction', snap.junction_id] })
      qc.invalidateQueries({ queryKey: ['history', snap.junction_id] })
    },
  })

  const saveOperator = (v: string) => {
    setOperator(v)
    try {
      localStorage.setItem('operator_id', v)
    } catch {
      /* storage unavailable: keep in memory only */
    }
  }

  const blocked = snap.fault
    ? `Junction is ${snap.fault.type}: reset the fault first`
    : snap.emergencies.length
      ? 'Emergency preemption active: manual overrides are refused until the emergency vehicle clears (use "Vehicle cleared" in the Status panel)'
      : snap.mode === 'MANUAL' && snap.in_transition
        ? 'Manual transition in progress: wait for signals to settle'
        : null
  const pendingPhase = m.isPending && m.variables?.command_type === 'MANUAL_GREEN_REQUEST' ? m.variables.phase : null
  const noOperator = !operator.trim()

  return (
    <section className="card">
      <header className="card-head">
        <h2>Operator commands</h2>
      </header>
      <p className="muted small">Operators submit intents only; the engine decides when it is safe to change signals.</p>
      <div className="form-row">
        <label>
          Operator ID
          <input value={operator} onChange={(e) => saveOperator(e.target.value)} maxLength={64} />
        </label>
        <label>
          Duration (s)
          <input
            type="number"
            min={1}
            max={snap.timing.manual_max_s}
            value={duration}
            onChange={(e) => setDuration(Number(e.target.value))}
          />
        </label>
      </div>
      <div className="btn-grid">
        {snap.phases.map((p) => {
          const active = snap.manual?.phase === p.name && snap.mode === 'MANUAL'
          return (
            <Btn
              key={p.name}
              variant={active ? 'primary' : 'default'}
              busy={pendingPhase === p.name}
              disabled={!!blocked || m.isPending || noOperator}
              title={blocked ?? `Request GREEN for ${p.directions.join(' + ')}`}
              onClick={() =>
                m.mutate({ command_type: 'MANUAL_GREEN_REQUEST', phase: p.name, operator_id: operator.trim(), duration_s: duration })
              }
            >
              Manual GREEN {p.name}
            </Btn>
          )
        })}
      </div>
      <Btn
        variant={snap.fault ? 'danger' : 'ghost'}
        className="full"
        busy={m.isPending && m.variables?.command_type === 'RETURN_TO_AUTOMATIC'}
        disabled={m.isPending || noOperator}
        onClick={() => m.mutate({ command_type: 'RETURN_TO_AUTOMATIC', operator_id: operator.trim() })}
      >
        {snap.fault ? 'Reset fault & return to automatic' : 'Return to automatic'}
      </Btn>
      {blocked && <p className="hint">{blocked}</p>}
    </section>
  )
}
