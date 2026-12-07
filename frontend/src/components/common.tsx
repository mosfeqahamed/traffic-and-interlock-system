import type { Mode } from '../types'

const MODE_TONE: Record<Mode, string> = {
  AUTOMATIC: 'ok',
  MANUAL: 'info',
  EMERGENCY: 'danger',
  DEGRADED: 'warn',
  FAIL_SAFE: 'danger',
}

export function ModeBadge({ mode }: { mode: Mode }) {
  return <span className={`badge badge-${MODE_TONE[mode]}`}>{mode.replace('_', ' ')}</span>
}

export function Spinner() {
  return <span className="spinner" aria-hidden="true" />
}

export function Btn({
  busy,
  children,
  variant = 'default',
  ...rest
}: React.ButtonHTMLAttributes<HTMLButtonElement> & { busy?: boolean; variant?: 'default' | 'primary' | 'danger' | 'ghost' }) {
  return (
    <button {...rest} className={`btn btn-${variant} ${rest.className ?? ''}`} disabled={rest.disabled || busy} aria-busy={busy}>
      {busy && <Spinner />}
      {children}
    </button>
  )
}
