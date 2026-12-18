import { useEffect, useState } from 'react'
import type { J } from '../api'
import { BackendBadge, Table } from '../components'
import { when } from '../format'
import { useApp } from '../state'

const ORDER = ['live verified', 'fixture only', 'configured', 'blocked', 'failed', 'unbuilt']

export function Integrations() {
  const { backend, tick } = useApp()
  const [h, setH] = useState<J | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [filter, setFilter] = useState<string>('built')
  useEffect(() => {
    setErr(null)
    backend.integrations().then(setH).catch((e: Error) => setErr(e.message))
  }, [backend, tick])
  const inv: J[] = h?.inventory ?? []
  const counts = ORDER.map((s) => [s, inv.filter((i) => i.status === s).length] as const)
  const shown = inv.filter((i) => (filter === 'all' ? true : filter === 'built' ? i.status !== 'unbuilt' : i.status === filter))
  return (
    <section className="scene">
      <header className="scene-head">
        <div>
          <div className="scene-id">Integration health</div>
          <h1>What is running, and what each adapter has earned</h1>
          <div className="decision">A probe says a product answered just now. A status is earned by a contract test: a health check never makes an adapter “live verified”.</div>
        </div>
        <div className="scene-meta"><BackendBadge result={null} />{h && <div className="persona">checked {when(h.checkedAt)}</div>}</div>
      </header>
      {err && <div className="banner error">{err}</div>}
      <h3>Running products</h3>
      <Table rows={h?.live ?? []} rowKey={(r) => r.id}
        cols={[{ key: 'up', label: '', render: (r) => <span className={`dot ${r.up ? 'up' : 'down'}`} /> },
               { key: 'name', label: 'Product' }, { key: 'profile', label: 'Profile' },
               { key: 'tids', label: 'Catalog IDs', render: (r) => r.tids.join(', ') || '–' },
               { key: 'detail', label: 'Answered' }, { key: 'ms', label: 'ms', num: true }]} />
      <h3>Adapter manifest ({inv.length} catalog entries, from {h?.generatedFrom})</h3>
      <div className="toggle">
        {[['built', 'All but unbuilt'], ...counts.map(([s, n]) => [s, `${s} (${n})`]), ['all', 'All']].map(([id, label]) => (
          <button key={id} className={filter === id ? 'on' : ''} onClick={() => setFilter(id)}>{label}</button>
        ))}
      </div>
      <Table rows={shown} rowKey={(r) => r.id}
        cols={[{ key: 'id', label: 'ID' }, { key: 'name', label: 'Integration' }, { key: 'group', label: 'Group' },
               { key: 'connectionType', label: 'Type' },
               { key: 'status', label: 'Status', render: (r) => <span className={`status s-${r.status.replace(/ /g, '-')}`}>{r.status}</span> },
               { key: 'upstreamVersion', label: 'Version', render: (r) => r.upstreamVersion ?? '–' }]} />
    </section>
  )
}
