export type Direction = 'NORTH' | 'SOUTH' | 'EAST' | 'WEST'
export type Signal = 'GREEN' | 'YELLOW' | 'RED' | 'UNKNOWN'
export type Mode = 'AUTOMATIC' | 'MANUAL' | 'EMERGENCY' | 'DEGRADED' | 'FAIL_SAFE'
export type Stage = 'GREEN' | 'YELLOW' | 'ALL_RED'
export type VehicleType = 'EMERGENCY' | 'TRUCK' | 'FORKLIFT' | 'EMPLOYEE_VEHICLE'
export type SimMode = 'AUTO_ACK' | 'MANUAL_ACK' | 'AUTO_NACK' | 'OFFLINE'

export const DIRECTIONS: Direction[] = ['NORTH', 'SOUTH', 'EAST', 'WEST']
export const VEHICLE_TYPES: VehicleType[] = ['TRUCK', 'FORKLIFT', 'EMPLOYEE_VEHICLE', 'EMERGENCY']
export const MODES: Mode[] = ['AUTOMATIC', 'MANUAL', 'EMERGENCY', 'DEGRADED', 'FAIL_SAFE']

export interface PhaseScore {
  phase: string
  queue: number
  priority: number
  oldest_wait_s: number
  red_for_s: number
  starving: boolean
  total: number
}

export interface QueuedVehicle {
  vehicle_id: string
  vehicle_type: VehicleType
  waiting_s: number
}

export interface PendingCommand {
  command_id: string
  stage: Stage
  phase: string | null
  forced: boolean
  sent_at: number
  deadline: number
  remaining_s: number
}

export interface JunctionSnapshot {
  junction_id: string
  name: string
  version: number
  server_time: number
  mode: Mode
  fault: { type: Mode; reason: string | null } | null
  stage: Stage
  phase: string | null
  stage_confirmed: boolean
  stage_elapsed_s: number | null
  stage_remaining_s: number | null
  in_transition: boolean
  approaches: Direction[]
  phases: { name: string; directions: Direction[]; score: PhaseScore }[]
  desired_signals: Partial<Record<Direction, Signal>>
  actual_signals: Partial<Record<Direction, Signal>>
  signals_in_sync: boolean
  controller: {
    status: string
    pending_command: PendingCommand | null
    simulator: { mode: SimMode; latency_ms: number }
  }
  queues: Partial<Record<Direction, { count: number; vehicles: QueuedVehicle[] }>>
  manual: { phase: string; operator_id: string; expires_at: number; remaining_s: number; suspended: boolean } | null
  emergencies: { vehicle_id: string; direction: Direction; phase: string; waiting_s: number }[]
  timing: Record<string, number>
  weights: Record<string, number>
}

export interface JunctionSummary {
  junction_id: string
  name: string
  mode: Mode
  approaches: Direction[]
}

export interface AuditItem {
  id: number
  at: number
  event_type: string
  mode: Mode
  direction: Direction | null
  phase: string | null
  directions: Direction[]
  details: Record<string, unknown>
}
