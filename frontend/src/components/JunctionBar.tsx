import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { ApiError, api } from '../api'
import { useToast } from '../hooks'
import type { Direction, JunctionSummary } from '../types'
import { Btn, ModeBadge } from './common'

const LAYOUTS: Record<string, { label: string; phases: { name: string; directions: Direction[] }[] }> = {
  two_phase: {
    label: '4-way, two phases (NS / EW)',
    phases: [
      { name: 'NS', directions: ['NORTH', 'SOUTH'] },
      { name: 'EW', directions: ['EAST', 'WEST'] },
    ],
  },
  corridor: {
    label: '4-way narrow corridor (one approach at a time)',
    phases: [
      { name: 'N', directions: ['NORTH'] },
      { name: 'E', directions: ['EAST'] },
      { name: 'S', directions: ['SOUTH'] },
      { name: 'W', directions: ['WEST'] },
    ],
  },
  t_junction: {
    label: 'T-junction (NS + East bay)',
    phases: [
      { name: 'NS', directions: ['NORTH', 'SOUTH'] },
      { name: 'E', directions: ['EAST'] },
    ],
  },
}

export function JunctionBar({
  junctions,
  selected,
  onSelect,
}: {
  junctions: JunctionSummary[]
  selected: string | null
  onSelect: (id: string) => void
}) {
  const [open, setOpen] = useState(false)
  return (
    <div className="junction-bar">
      <nav className="tabs" aria-label="Junctions">
        {junctions.map((j) => (
          <button key={j.junction_id} className={`tab ${selected === j.junction_id ? 'active' : ''}`} onClick={() => onSelect(j.junction_id)}>
            <span>{j.name}</span>
            <ModeBadge mode={j.mode} />
          </button>
        ))}
      </nav>
      <Btn variant="ghost" onClick={() => setOpen(true)}>
        + New junction
      </Btn>
      {open && (
        <CreateJunctionDialog
          onClose={() => setOpen(false)}
          onCreated={(id) => {
            setOpen(false)
            onSelect(id)
          }}
          suggestedId={nextId(junctions)}
        />
      )}
    </div>
  )
}

function nextId(junctions: JunctionSummary[]) {
  const used = new Set(junctions.map((j) => j.junction_id))
  for (const c of 'BCDEFGHIJKLMNOPQRSTUVWXYZ') if (!used.has(c)) return c
  return ''
}

function CreateJunctionDialog({ onClose, onCreated, suggestedId }: { onClose: () => void; onCreated: (id: string) => void; suggestedId: string }) {
  const qc = useQueryClient()
  const toast = useToast()
  const [id, setId] = useState(suggestedId)
  const [name, setName] = useState(suggestedId ? `Junction ${suggestedId}` : '')
  const [layout, setLayout] = useState('two_phase')
  const [minGreen, setMinGreen] = useState(10)
  const [maxGreen, setMaxGreen] = useState(60)
  const m = useMutation({
    mutationFn: () =>
      api.createJunction({ junction_id: id.trim(), name: name.trim(), phases: LAYOUTS[layout].phases, timing: { min_green_s: minGreen, max_green_s: maxGreen } }),
    onSuccess: async (snap) => {
      // Refresh the list *before* switching, otherwise the "selected junction no
      // longer exists" guard in App would bounce the selection back.
      await qc.refetchQueries({ queryKey: ['junctions'] })
      qc.setQueryData(['junction', snap.junction_id], snap)
      toast('success', 'Junction created', `${snap.name} is initialising (ALL RED).`)
      onCreated(snap.junction_id)
    },
  })
  const err = m.error instanceof ApiError ? m.error : null
  return (
    <div className="modal-backdrop" onClick={onClose}>
      <form
        className="modal card"
        onClick={(e) => e.stopPropagation()}
        onSubmit={(e) => {
          e.preventDefault()
          m.mutate()
        }}
      >
        <header className="card-head">
          <h2>Create junction</h2>
          <button type="button" className="btn btn-ghost" onClick={onClose} aria-label="Close">
            ✕
          </button>
        </header>
        <label>
          Junction ID
          <input value={id} onChange={(e) => setId(e.target.value)} pattern="[A-Za-z0-9_-]{1,32}" required autoFocus />
        </label>
        <label>
          Name
          <input value={name} onChange={(e) => setName(e.target.value)} required maxLength={128} />
        </label>
        <label>
          Layout
          <select value={layout} onChange={(e) => setLayout(e.target.value)}>
            {Object.entries(LAYOUTS).map(([k, v]) => (
              <option key={k} value={k}>
                {v.label}
              </option>
            ))}
          </select>
        </label>
        <div className="form-row">
          <label>
            Min green (s)
            <input type="number" min={1} value={minGreen} onChange={(e) => setMinGreen(Number(e.target.value))} />
          </label>
          <label>
            Max green (s)
            <input type="number" min={1} value={maxGreen} onChange={(e) => setMaxGreen(Number(e.target.value))} />
          </label>
        </div>
        <p className="muted small">Yellow (5s) and all-red (2s) clearance are safety minimums and cannot be shortened.</p>
        {m.isError && <div className="alert alert-danger">{err ? `${err.code}: ${err.message}` : String(m.error)}</div>}
        <div className="btn-row end">
          <Btn type="button" variant="ghost" onClick={onClose}>
            Cancel
          </Btn>
          <Btn type="submit" variant="primary" busy={m.isPending}>
            Create
          </Btn>
        </div>
      </form>
    </div>
  )
}
