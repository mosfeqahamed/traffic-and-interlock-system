import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ApiError, api } from './api'
import { useJunctionLive } from './hooks'
import { AuditLog } from './components/AuditLog'
import { ControllerPanel } from './components/ControllerPanel'
import { IntersectionView } from './components/IntersectionView'
import { JunctionBar } from './components/JunctionBar'
import { OperatorPanel } from './components/OperatorPanel'
import { SimulationPanel } from './components/SimulationPanel'
import { StatusPanel } from './components/StatusPanel'
import { StressTestPanel } from './components/StressTestPanel'
import { Spinner } from './components/common'

function storedJunction(): string | null {
  try {
    return localStorage.getItem('junction_id')
  } catch {
    return null
  }
}

export default function App() {
  const junctions = useQuery({ queryKey: ['junctions'], queryFn: api.listJunctions, refetchInterval: 3000 })
  const [selected, setSelected] = useState<string | null>(storedJunction)

  useEffect(() => {
    const list = junctions.data
    if (list && list.length && !list.some((j) => j.junction_id === selected)) setSelected(list[0].junction_id)
  }, [junctions.data, selected])

  const select = (id: string) => {
    setSelected(id)
    try {
      localStorage.setItem('junction_id', id)
    } catch {
      /* ignore */
    }
  }

  const live = useJunctionLive(selected)
  const snap = live.data
  // failureReason is set on the first failed attempt (before retries finish), so
  // the banner appears immediately instead of after the retry back-off.
  const isOffline = (e: unknown) => e instanceof ApiError && e.offline
  const offline =
    isOffline(junctions.error ?? junctions.failureReason) || (!!selected && isOffline(live.error ?? live.failureReason))

  const conn = offline ? ['offline', 'Backend offline'] : live.stream === 'live' ? ['live', 'Live (SSE)'] : ['polling', 'Polling']

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <span className="logo" aria-hidden="true">
            ⛟
          </span>
          <div>
            <h1>Interlock Operator Console</h1>
            <p className="muted small">Factory floor traffic &amp; bay interlock</p>
          </div>
        </div>
        <span className={`conn conn-${conn[0]}`}>
          <span className="dot" /> {conn[1]}
        </span>
      </header>

      {offline && (
        <div className="banner banner-danger" role="alert">
          <strong>Backend unreachable.</strong> Retrying automatically. {snap ? 'Showing last known state; controls may fail.' : ''}
        </div>
      )}

      {junctions.data && <JunctionBar junctions={junctions.data} selected={selected} onSelect={select} />}

      {!snap ? (
        <div className="loading big">
          {offline ? (
            <span>Waiting for the backend API (start it with `uvicorn app.main:app`)…</span>
          ) : junctions.isError ? (
            <span>Failed to load junctions.</span>
          ) : (
            <>
              <Spinner /> {junctions.isLoading ? 'Connecting to backend…' : 'Loading junction…'}
            </>
          )}
        </div>
      ) : (
        <main className="layout">
          <div className="col col-view">
            <section className="card view-card">
              <header className="card-head">
                <h2>
                  {snap.name} <span className="muted small">v{snap.version}</span>
                </h2>
                {snap.in_transition && <span className="pill pill-info">transition in progress</span>}
              </header>
              <IntersectionView snap={snap} />
              <p className="legend muted small">
                DES = desired (commanded) · ACT = actual (controller-confirmed) · orange frame = diverged · <b>?</b> = unknown
              </p>
            </section>
            <StatusPanel snap={snap} />
          </div>
          <div className="col col-controls">
            <StressTestPanel snap={snap} />
            <SimulationPanel snap={snap} />
            <OperatorPanel snap={snap} />
            <ControllerPanel snap={snap} />
          </div>
          <div className="col-full">
            <AuditLog junctionId={snap.junction_id} />
          </div>
        </main>
      )}
    </div>
  )
}
