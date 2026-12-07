import { useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from '../api'
import { describeError, useToast } from '../hooks'
import type { JunctionSnapshot } from '../types'
import { Btn, ModeBadge } from './common'

/** Emergency preemption only ends when the vehicle's sensor reports it cleared;
 *  this simulates that sensor event for each queued emergency vehicle. */
function EmergencyAlert({ snap }: { snap: JunctionSnapshot }) {
  const toast = useToast()
  const qc = useQueryClient()
  const clear = useMutation({
    mutationFn: (vehicleId: string) =>
      api.sendTelemetry({
        event_type: 'VEHICLE_CLEARED',
        junction_id: snap.junction_id,
        vehicle_id: vehicleId,
        vehicle_type: 'EMERGENCY',
        sequence_no: Date.now(),
      }),
    onSuccess: (r) => toast(r.outcome === 'ACCEPTED' ? 'success' : 'info', 'Emergency vehicle cleared', r.message),
    onError: (e) => toast('error', ...describeError(e)),
    onSettled: () => {
      qc.invalidateQueries({ queryKey: ['junction', snap.junction_id] })
      qc.invalidateQueries({ queryKey: ['history', snap.junction_id] })
    },
  })
  return (
    <div className="alert alert-danger">
      <strong>Emergency preemption</strong>: holding green until each emergency vehicle clears.
      <ul className="emergency-list">
        {snap.emergencies.map((e) => (
          <li key={e.vehicle_id}>
            <span>
              {e.vehicle_id} from {e.direction} ({e.phase}) · waiting {Math.round(e.waiting_s)}s
            </span>
            <Btn
              variant="ghost"
              busy={clear.isPending && clear.variables === e.vehicle_id}
              disabled={clear.isPending}
              onClick={() => clear.mutate(e.vehicle_id)}
            >
              Vehicle cleared
            </Btn>
          </li>
        ))}
      </ul>
    </div>
  )
}

const CONTROLLER_TONE: Record<string, string> = {
  ONLINE: 'ok',
  AWAITING_ACK: 'info',
  UNKNOWN: 'muted',
  NACK: 'warn',
  TIMEOUT: 'warn',
  OFFLINE: 'danger',
}

export function StatusPanel({ snap }: { snap: JunctionSnapshot }) {
  const pending = snap.controller.pending_command
  return (
    <section className="card">
      <header className="card-head">
        <h2>Status</h2>
        <ModeBadge mode={snap.mode} />
      </header>

      {snap.fault && (
        <div className={`alert ${snap.fault.type === 'FAIL_SAFE' ? 'alert-danger' : 'alert-warn'}`}>
          <strong>{snap.fault.type.replace('_', ' ')}</strong>: {snap.fault.reason}. Holding ALL RED. Send <em>Reset fault</em> once the
          controller is healthy.
        </div>
      )}
      {snap.emergencies.length > 0 && <EmergencyAlert snap={snap} />}
      {snap.manual && (
        <div className="alert alert-info">
          <strong>Manual override{snap.manual.suspended ? ' (suspended)' : ''}</strong>: {snap.manual.phase} by {snap.manual.operator_id},
          expires in {Math.round(snap.manual.remaining_s)}s
        </div>
      )}

      <dl className="kv">
        <dt>Stage</dt>
        <dd>
          {snap.stage.replace('_', ' ')}
          {snap.phase ? ` · ${snap.phase}` : ''}
          {snap.stage_remaining_s != null && ` · ${snap.stage_remaining_s.toFixed(1)}s left`}
          {snap.stage === 'GREEN' && snap.stage_elapsed_s != null && ` · ${snap.stage_elapsed_s.toFixed(0)}s elapsed`}
        </dd>
        <dt>Controller</dt>
        <dd>
          <span className={`pill pill-${CONTROLLER_TONE[snap.controller.status] ?? 'muted'}`}>{snap.controller.status}</span>
          <span className="muted small"> sim: {snap.controller.simulator.mode}</span>
        </dd>
        <dt>Pending cmd</dt>
        <dd>
          {pending ? (
            <>
              <code>{pending.command_id}</code> {pending.stage}
              {pending.phase ? `(${pending.phase})` : ''}
              {pending.forced && <span className="pill pill-warn">forced</span>}
              <span className="muted small"> timeout in {pending.remaining_s.toFixed(1)}s</span>
            </>
          ) : (
            <span className="muted">none</span>
          )}
        </dd>
        <dt>Desired = actual</dt>
        <dd>
          {snap.signals_in_sync ? (
            <span className="pill pill-ok">in sync</span>
          ) : (
            <span className="pill pill-warn">diverged / unconfirmed</span>
          )}
        </dd>
      </dl>

      <table className="table compact">
        <thead>
          <tr>
            <th>Phase</th>
            <th title="Vehicles queued">Q</th>
            <th title="Sum of priority weights">Prio</th>
            <th title="Oldest wait (s)">Wait</th>
            <th title="Time since last served (s)">Red</th>
            <th>Score</th>
          </tr>
        </thead>
        <tbody>
          {snap.phases.map((p) => (
            <tr key={p.name} className={snap.phase === p.name && snap.stage === 'GREEN' ? 'row-active' : undefined}>
              <td>
                <strong>{p.name}</strong> <span className="muted small">{p.directions.map((d) => d[0]).join('+')}</span>
              </td>
              <td>{p.score.queue}</td>
              <td>{p.score.priority}</td>
              <td>{p.score.oldest_wait_s.toFixed(0)}</td>
              <td>{p.score.red_for_s.toFixed(0)}</td>
              <td>
                {p.score.total.toFixed(1)}
                {p.score.starving && <span className="pill pill-danger">starving</span>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="muted small formula">
        score = {snap.weights.queue}·queue + {snap.weights.priority}·Σpriority + {snap.weights.wait}·oldest_wait + {snap.weights.starvation_boost} if red &gt;{' '}
        {snap.timing.starvation_s}s
      </p>
    </section>
  )
}
