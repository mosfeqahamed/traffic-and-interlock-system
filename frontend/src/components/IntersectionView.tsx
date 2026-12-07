import type { Direction, JunctionSnapshot, Signal, VehicleType } from '../types'

const LAMP: Record<'RED' | 'YELLOW' | 'GREEN', string> = { RED: '#ef4444', YELLOW: '#f59e0b', GREEN: '#22c55e' }
const STOPLINE: Record<Signal, string> = { RED: '#ef4444', YELLOW: '#f59e0b', GREEN: '#22c55e', UNKNOWN: '#94a3b8' }
const VEHICLE: Record<VehicleType, { fill: string; label: string }> = {
  EMERGENCY: { fill: '#dc2626', label: 'EMG' },
  TRUCK: { fill: '#2563eb', label: 'TRK' },
  FORKLIFT: { fill: '#d97706', label: 'FLT' },
  EMPLOYEE_VEHICLE: { fill: '#64748b', label: 'EMP' },
}

// Geometry: roads are 80px wide, junction box spans 170..250 on both axes.
const HEAD_POS: Record<Direction, [number, number]> = {
  NORTH: [124, 96],
  EAST: [266, 96],
  SOUTH: [266, 272],
  WEST: [124, 272],
}
const STOP: Record<Direction, [number, number, number, number]> = {
  NORTH: [172, 164, 36, 5],
  SOUTH: [212, 251, 36, 5],
  EAST: [251, 172, 5, 36],
  WEST: [164, 212, 5, 36],
}
const MAX_SHOWN = 7

function SignalHead({ x, y, signal, desired }: { x: number; y: number; signal: Signal; desired?: boolean }) {
  const lamps: ('RED' | 'YELLOW' | 'GREEN')[] = ['RED', 'YELLOW', 'GREEN']
  return (
    <g transform={`translate(${x},${y})`}>
      <rect
        width={16}
        height={46}
        rx={4}
        fill="#0f172a"
        stroke={desired ? '#94a3b8' : '#334155'}
        strokeDasharray={desired ? '3 2' : undefined}
      />
      {lamps.map((l, i) => (
        <circle key={l} cx={8} cy={8 + i * 15} r={5} fill={signal === l ? LAMP[l] : '#1e293b'} opacity={signal === l ? 1 : 0.9} />
      ))}
      {signal === 'UNKNOWN' && (
        <text x={8} y={27} textAnchor="middle" fontSize={14} fontWeight={700} fill="#f8fafc">
          ?
        </text>
      )}
    </g>
  )
}

function Approach({ d, snap }: { d: Direction; snap: JunctionSnapshot }) {
  const [x, y] = HEAD_POS[d]
  const desired = snap.desired_signals[d] ?? 'RED'
  const actual = snap.actual_signals[d] ?? 'UNKNOWN'
  const mismatch = desired !== actual
  const count = snap.queues[d]?.count ?? 0
  return (
    <g>
      {mismatch && <rect x={x - 6} y={y - 18} width={54} height={74} rx={6} fill="none" stroke="#f97316" strokeWidth={2} strokeDasharray="4 3" />}
      <text x={x + 18} y={y - 6} textAnchor="middle" fontSize={10} fontWeight={700} className="svg-label">
        {d}
      </text>
      <SignalHead x={x} y={y} signal={desired} desired />
      <SignalHead x={x + 22} y={y} signal={actual} />
      <text x={x + 8} y={y + 56} textAnchor="middle" fontSize={8} className="svg-muted">
        DES
      </text>
      <text x={x + 30} y={y + 56} textAnchor="middle" fontSize={8} className="svg-muted">
        ACT
      </text>
      <g transform={`translate(${d === 'EAST' || d === 'SOUTH' ? x + 44 : x - 22},${y + 14})`}>
        <circle r={11} cx={8} cy={8} fill={count ? '#1d4ed8' : '#94a3b8'} />
        <text x={8} y={12} textAnchor="middle" fontSize={11} fontWeight={700} fill="#fff">
          {count}
        </text>
      </g>
      <rect x={STOP[d][0]} y={STOP[d][1]} width={STOP[d][2]} height={STOP[d][3]} fill={STOPLINE[actual]} />
    </g>
  )
}

function QueueChips({ d, snap }: { d: Direction; snap: JunctionSnapshot }) {
  const vehicles = snap.queues[d]?.vehicles ?? []
  const shown = vehicles.slice(0, MAX_SHOWN)
  const extra = vehicles.length - shown.length
  const place = (i: number): [number, number, number, number] => {
    // [x, y, w, h] of the i-th vehicle from the stop line outward
    switch (d) {
      case 'NORTH':
        return [176, 146 - i * 20, 28, 15]
      case 'SOUTH':
        return [216, 259 + i * 20, 28, 15]
      case 'EAST':
        return [259 + i * 22, 182, 19, 16]
      case 'WEST':
        return [142 - i * 22, 222, 19, 16]
    }
  }
  return (
    <g>
      {shown.map((v, i) => {
        const [x, y, w, h] = place(i)
        const style = VEHICLE[v.vehicle_type]
        return (
          <g key={v.vehicle_id} className={v.vehicle_type === 'EMERGENCY' ? 'pulse' : undefined}>
            <title>{`${v.vehicle_id} · ${v.vehicle_type} · waiting ${v.waiting_s}s`}</title>
            <rect x={x} y={y} width={w} height={h} rx={3} fill={style.fill} />
            <text x={x + w / 2} y={y + h / 2 + 3} textAnchor="middle" fontSize={w > 20 ? 8 : 6} fontWeight={700} fill="#fff">
              {style.label}
            </text>
          </g>
        )
      })}
      {extra > 0 &&
        (() => {
          const [x, y] = place(MAX_SHOWN)
          return (
            <text x={x + 10} y={y + 11} fontSize={10} fontWeight={700} className="svg-label">
              +{extra}
            </text>
          )
        })()}
    </g>
  )
}

export function IntersectionView({ snap }: { snap: JunctionSnapshot }) {
  const present = new Set(snap.approaches)
  const arm = (d: Direction) => (present.has(d) ? 'var(--road)' : 'var(--road-disabled)')
  const stageColour = snap.stage === 'GREEN' ? '#22c55e' : snap.stage === 'YELLOW' ? '#f59e0b' : '#ef4444'
  return (
    <svg viewBox="0 0 420 420" className="intersection" role="img" aria-label={`Junction ${snap.name} intersection view`}>
      <rect x={0} y={0} width={420} height={420} fill="var(--ground)" rx={12} />
      {/* road arms */}
      <rect x={170} y={0} width={80} height={170} fill={arm('NORTH')} />
      <rect x={170} y={250} width={80} height={170} fill={arm('SOUTH')} />
      <rect x={250} y={170} width={170} height={80} fill={arm('EAST')} />
      <rect x={0} y={170} width={170} height={80} fill={arm('WEST')} />
      <rect x={170} y={170} width={80} height={80} fill="var(--road)" />
      {/* lane dividers */}
      <line x1={210} y1={0} x2={210} y2={170} stroke="#e2e8f0" strokeDasharray="8 8" strokeWidth={2} />
      <line x1={210} y1={250} x2={210} y2={420} stroke="#e2e8f0" strokeDasharray="8 8" strokeWidth={2} />
      <line x1={0} y1={210} x2={170} y2={210} stroke="#e2e8f0" strokeDasharray="8 8" strokeWidth={2} />
      <line x1={250} y1={210} x2={420} y2={210} stroke="#e2e8f0" strokeDasharray="8 8" strokeWidth={2} />

      {/* centre status */}
      <rect x={180} y={186} width={60} height={48} rx={6} fill="#0f172a" opacity={0.85} />
      <text x={210} y={203} textAnchor="middle" fontSize={10} fontWeight={700} fill={stageColour}>
        {snap.stage.replace('_', ' ')}
      </text>
      <text x={210} y={216} textAnchor="middle" fontSize={9} fill="#e2e8f0">
        {snap.phase ?? '—'}
      </text>
      <text x={210} y={228} textAnchor="middle" fontSize={9} fill="#cbd5e1">
        {snap.stage_remaining_s != null ? `${snap.stage_remaining_s.toFixed(1)}s` : snap.stage_confirmed ? '' : 'awaiting ACK'}
      </text>

      {snap.approaches.map((d) => (
        <QueueChips key={`q-${d}`} d={d} snap={snap} />
      ))}
      {snap.approaches.map((d) => (
        <Approach key={d} d={d} snap={snap} />
      ))}
    </svg>
  )
}
