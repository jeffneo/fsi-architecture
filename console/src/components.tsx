import { InteractiveNvlWrapper } from '@neo4j-nvl/react'
import type { NVL, NvlOptions } from '@neo4j-nvl/base'
import { useMemo, useRef, useState, type ReactNode } from 'react'
import type { J, Result, ViewDef } from './api'
import { PERSONAS, when } from './format'
import type { Graph } from './graph'
import { useApp, type Loaded } from './state'

// ---------- backend badge: on every screen, what answered and how fresh it is ----------
export function BackendBadge({ result }: { result: Result | null }) {
  const { backend, status } = useApp()
  if (backend.mode === 'recorded') {
    const r = backend.recording!
    return (
      <div className="badge recorded" title="Answers come from a recording, not from the running systems">
        <strong>RECORDED</strong> {when(r.recordedAt)} · build {r.build.commit.slice(0, 7)}
        {r.build.dirty ? ' (+uncommitted)' : ''} · contract {r.build.ontologyVersion} · run {r.run}
      </div>
    )
  }
  const gw = status?.gateway
  return (
    <div className={`badge ${gw?.up ? 'live' : 'down'}`} title="Answers come from the running gateway">
      <strong>{gw?.up ? 'LIVE' : 'GATEWAY DOWN'}</strong> gateway {gw?.mode ?? '?'} mode · contract{' '}
      {result?.body?.ontologyVersion ?? gw?.ontologyVersion ?? '?'} · snapshot {result?.body?.snapshotId ?? status?.run ?? '?'}
      {result?.ms != null ? ` · ${result.ms} ms` : ''}
    </div>
  )
}

// ---------- stale banner: from the response itself (stale + sourceWatermarks), never inferred ----------
export function StaleBanner({ body }: { body: J | undefined }) {
  if (!body || !body.stale) return null
  const paused: J[] = (body.sourceWatermarks ?? []).filter((w: J) => w.pausedAt)
  return (
    <div className="banner stale" role="alert">
      <strong>Stale.</strong>{' '}
      {paused.length
        ? paused.map((w) => (
            <span key={w.feed}>
              Feed <code>{w.feed}</code> paused since {when(w.pausedAt)}: {w.pendingEvents} source event
              {w.pendingEvents === 1 ? '' : 's'} waiting. Figures reflect position {w.position}.{' '}
            </span>
          ))
        : 'No source feed has been applied for this run.'}
    </div>
  )
}

// ---------- as-of clock: the fixture's moments for this screen ----------
export function AsOfClock({ views, current, onPick }: { views: ViewDef[]; current: ViewDef | undefined; onPick: (v: ViewDef) => void }) {
  const stops = views.filter((v) => v.asOf)
  if (!stops.length) return null
  return (
    <div className="clock" aria-label="As-of clock">
      <span className="clock-label">as of</span>
      {stops.map((v) => (
        <button key={v.id} className={v.id === current?.id ? 'stop on' : 'stop'} onClick={() => onPick(v)}>
          <span className="stop-label">{v.label}</span>
          <span className="stop-time">{when(v.asOf)}</span>
        </button>
      ))}
    </div>
  )
}

export function Toggle({ options, value, onChange }: { options: { id: string; label: string }[]; value: string; onChange: (id: string) => void }) {
  return (
    <div className="toggle">
      {options.map((o) => (
        <button key={o.id} className={o.id === value ? 'on' : ''} onClick={() => onChange(o.id)}>
          {o.label}
        </button>
      ))}
    </div>
  )
}

// ---------- architecture frame ----------
export function Frame({
  scene,
  persona,
  loaded,
  tools,
  children,
  baseline,
}: {
  scene: string
  persona: string
  loaded: Loaded
  tools?: ReactNode
  children: ReactNode
  baseline?: ReactNode
}) {
  const { catalog, showBaseline, setShowBaseline, setDrawer } = useApp()
  const s = catalog.scenes.find((x) => x.id === scene)!
  const r = loaded.result
  return (
    <section className="scene">
      <header className="scene-head">
        <div>
          <div className="scene-id">Architecture {scene} · {s.team}</div>
          <h1>{s.title}</h1>
          <div className="decision">Decision: {s.decision}</div>
        </div>
        <div className="scene-meta">
          <BackendBadge result={r} />
          <div className="persona">Persona: <strong>{PERSONAS[persona] ?? persona}</strong> · tenant N (Northstar Bank)</div>
          <div className="head-actions">
            <label className="switch">
              <input type="checkbox" checked={showBaseline} onChange={(e) => setShowBaseline(e.target.checked)} /> Baseline beside graph
            </label>
            {r && (
              <button className="link" onClick={() => setDrawer({ title: `Architecture ${scene}: sources and envelope`, result: r })}>
                Sources ▸
              </button>
            )}
          </div>
        </div>
      </header>
      {tools && <div className="scene-tools">{tools}</div>}
      <StaleBanner body={r?.body} />
      {loaded.error && <div className="banner error">Request failed: {loaded.error}</div>}
      {r && r.status >= 400 && (
        <div className="banner error">
          HTTP {r.status} {r.body.error}: {r.body.message}
        </div>
      )}
      <div className={showBaseline && baseline ? 'compare' : 'single'}>
        {showBaseline && baseline && (
          <div className="panel baseline-panel">
            <div className="panel-tag">Incumbent method</div>
            {baseline}
          </div>
        )}
        <div className="panel graph-panel">
          {showBaseline && baseline && <div className="panel-tag graph">Graph</div>}
          {loaded.loading && !r ? <div className="loading">Loading…</div> : r && r.status < 400 ? children : null}
        </div>
      </div>
    </section>
  )
}

export function BaselineBody({ loaded, children }: { loaded: Loaded; children: (b: J) => ReactNode }) {
  if (loaded.loading && !loaded.result) return <div className="loading">Running the incumbent method…</div>
  if (loaded.error) return <div className="banner error">{loaded.error}</div>
  const b = loaded.result?.body
  if (!b) return null
  if (loaded.result!.status >= 400) return <div className="banner error">HTTP {loaded.result!.status}: {b.message ?? b.error}</div>
  return (
    <>
      {b.question && <p className="question">{b.question}</p>}
      {children(b)}
    </>
  )
}

// ---------- tables ----------
export interface Col<T> {
  key: string
  label: string
  render?: (row: T) => ReactNode
  num?: boolean
}

export function Table<T extends J>({ cols, rows, rowKey, selected, onSelect, empty = 'None' }: {
  cols: Col<T>[]
  rows: T[]
  rowKey: (r: T) => string
  selected?: string | null
  onSelect?: (key: string | null) => void
  empty?: string
}) {
  if (!rows.length) return <div className="empty">{empty}</div>
  return (
    <table className="grid">
      <thead>
        <tr>{cols.map((c) => <th key={c.key} className={c.num ? 'num' : ''}>{c.label}</th>)}</tr>
      </thead>
      <tbody>
        {rows.map((r) => {
          const k = rowKey(r)
          return (
            <tr key={k} className={`${onSelect ? 'clickable' : ''} ${k === selected ? 'selected' : ''}`}
                onClick={onSelect ? () => onSelect(k === selected ? null : k) : undefined}>
              {cols.map((c) => (
                <td key={c.key} className={c.num ? 'num' : ''}>{c.render ? c.render(r) : String(r[c.key] ?? '–')}</td>
              ))}
            </tr>
          )
        })}
      </tbody>
    </table>
  )
}

export function Stat({ label, value, tone, note }: { label: string; value: ReactNode; tone?: 'bad' | 'ok' | 'warn'; note?: ReactNode }) {
  return (
    <div className={`stat ${tone ?? ''}`}>
      <div className="stat-label">{label}</div>
      <div className="stat-value">{value}</div>
      {note && <div className="stat-note">{note}</div>}
    </div>
  )
}

// ---------- path viewer (NVL) ----------
export function PathViewer({ graph, height = 340, layout = 'hierarchical', direction = 'right', onNodeClick }: {
  graph: Graph
  height?: number
  layout?: 'hierarchical' | 'forceDirected'
  direction?: 'right' | 'down'
  onNodeClick?: (id: string) => void
}) {
  const nvl = useRef<NVL>(null)
  const [failed, setFailed] = useState<string | null>(null)
  const ids = useMemo(() => graph.nodes.map((n) => n.id), [graph])
  const options: NvlOptions = useMemo(
    () => ({
      disableTelemetry: true, // no usage events leave the laptop
      layout,
      layoutOptions: layout === 'hierarchical' ? { direction, packing: 'stack' } : undefined,
      renderer: 'canvas', // captions need the canvas renderer
      initialZoom: 1,
      minZoom: 0.2,
      maxZoom: 3,
    }),
    [layout, direction],
  )
  const callbacks = useMemo(() => ({ onLayoutDone: () => nvl.current?.fit(nvl.current.getNodes().map((n) => n.id)) }), [])
  const mouse = useMemo(
    () => ({ onZoomAndPan: true, onPan: true, onDrag: true, onHover: true, onNodeClick: onNodeClick ? (n: { id: string }) => onNodeClick(n.id) : true }),
    [onNodeClick],
  )
  if (failed) return <div className="banner error">Path viewer unavailable: {failed}</div>
  if (!graph.nodes.length) return <div className="empty">No path to draw.</div>
  return (
    <div className="viewer">
      <div style={{ height }}>
        <InteractiveNvlWrapper
          key={ids.join(',')}
          ref={nvl}
          nodes={graph.nodes}
          rels={graph.rels}
          nvlOptions={options}
          nvlCallbacks={callbacks}
          mouseEventCallbacks={mouse}
          onInitializationError={(e) => setFailed(String(e))}
        />
      </div>
      <div className="viewer-foot">
        <span>{graph.nodes.length} nodes · {graph.rels.length} relationships</span>
        {graph.omitted > 0 && <span className="warn"> · {graph.omitted} more paths not drawn (expansion limit)</span>}
        <button className="link" onClick={() => nvl.current?.fit(ids)}>Fit</button>
      </div>
    </div>
  )
}

// ---------- source drawer ----------
export function SourceDrawer() {
  const { drawer, setDrawer } = useApp()
  const [raw, setRaw] = useState(false)
  if (!drawer) return null
  const b = drawer.result.body
  const env: [string, ReactNode][] = [
    ['Backend', drawer.result.backend === 'recorded' ? 'recorded run' : 'live gateway'],
    ['requestId', b.requestId],
    ['snapshotId', b.snapshotId],
    ['ontology', `${b.ontologyId} ${b.ontologyVersion}`],
    ['asOf', b.asOf ? when(b.asOf) : 'not applicable'],
    ['stale', String(b.stale)],
  ]
  return (
    <aside className="drawer" aria-label="Source drawer">
      <div className="drawer-head">
        <strong>{drawer.title}</strong>
        <button className="link" onClick={() => setDrawer(null)}>Close ✕</button>
      </div>
      <dl className="kv">{env.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v ?? '–'}</dd></div>)}</dl>
      <h3>Source watermarks</h3>
      <Table
        cols={[{ key: 'feed', label: 'Feed' }, { key: 'position', label: 'Position', num: true },
               { key: 'appliedAt', label: 'Applied', render: (w) => when(w.appliedAt) },
               { key: 'pausedAt', label: 'Paused', render: (w) => (w.pausedAt ? `${when(w.pausedAt)} (${w.pendingEvents} waiting)` : 'running') }]}
        rows={b.sourceWatermarks ?? []} rowKey={(w) => w.feed} empty="No feed applied" />
      {b.citations?.length > 0 && (
        <>
          <h3>Citations</h3>
          <ul className="cites">
            {b.citations.map((c: J) => (
              <li key={c.chunkId}>
                <strong>{c.docId}</strong> page {c.page} ¶{c.paragraph} · scope {c.scope} · published {c.published}
                <div className="hash">sha256 {String(c.contentHash).slice(0, 16)}…</div>
              </li>
            ))}
          </ul>
        </>
      )}
      <h3>Evidence IDs</h3>
      <div className="chips">{(b.evidenceIds ?? []).map((e: string) => <code key={e}>{e}</code>)}</div>
      <h3>Exclusions</h3>
      <pre className="json small">{JSON.stringify(b.exclusions ?? {}, null, 1)}</pre>
      <button className="link" onClick={() => setRaw(!raw)}>{raw ? 'Hide' : 'Show'} full response</button>
      {raw && <pre className="json">{JSON.stringify(b, null, 2)}</pre>}
    </aside>
  )
}
