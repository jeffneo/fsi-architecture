// One architecture as a story: the response graph glowing on the left, and beside it a card in the style of
// graph-screen's integration focus that tells one chapter at a time, with Back, Play and Next. Every sentence on the card is built from the gateway's response for this persona; nothing is canned
// except the connecting words.

import { useEffect, useState, type ReactNode } from 'react'
import type { J, ViewDef } from '../api'
import { PERSONAS, when } from '../format'
import type { Graph } from '../graph'
import { useApp, type Loaded } from '../state'
import { ARCH, SCENE_HUE } from './kinds'
import { Stage } from './Stage'

const DWELL = 9

export interface Chapter {
  id: string
  title: string
  /** The sentence the chapter exists to say. */
  lead: ReactNode
  body?: ReactNode
  /** Node ids lit on the stage; null or empty lights everything. */
  focus?: string[] | null
  labels?: string[] | null
  /** A different graph for this chapter (architecture G draws each definition). */
  graph?: Graph | null
  /** Something other than a graph in the middle of the stage (architecture D's scoreboard). */
  board?: ReactNode
  actions?: ReactNode
  tone?: 'bad' | 'ok' | 'warn'
}

export interface AsOf {
  views: ViewDef[]
  current: ViewDef | undefined
  onPick: (v: ViewDef) => void
}

export function Story({ scene, persona, loaded, chapters, graph, board, asOf, details, chips }: {
  scene: string
  persona: string
  loaded: Loaded
  chapters: Chapter[]
  graph?: Graph | null
  board?: ReactNode
  asOf?: AsOf
  details?: ReactNode
  chips?: ReactNode
}) {
  const { catalog, setDrawer } = useApp()
  const s = catalog.scenes.find((x) => x.id === scene)!
  const [i, setI] = useState(0)
  const [playing, setPlaying] = useState(false)
  const [sheet, setSheet] = useState(false)
  const n = chapters.length
  const at = Math.min(i, Math.max(0, n - 1))
  const c: Chapter | undefined = chapters[at]
  const r = loaded.result
  const body: J | undefined = r?.body

  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).closest('input, select, textarea')) return
      if (e.key === 'ArrowRight') setI((x) => Math.min(n - 1, x + 1))
      else if (e.key === 'ArrowLeft') setI((x) => Math.max(0, x - 1))
      else if (e.key === ' ') {
        e.preventDefault()
        setPlaying((p) => !p)
      } else if (e.key === 'Escape') {
        if (sheet) setSheet(false)
        else window.location.hash = '#/'
      } else return
    }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  }, [n, sheet])

  const shown = c?.graph ?? graph
  const centre = c?.board ?? board
  const failed = loaded.error ?? (r && r.status >= 400 ? `HTTP ${r.status} ${r.body.error}: ${r.body.message}` : null)
  const a = ARCH[scene]

  return (
    <section className={`story scene-${scene}`} style={{ ['--c' as string]: SCENE_HUE[scene] }}>
      <a className="int-back" href="#/"><span>← All architectures</span><b>{s.title}</b></a>

      {asOf && asOf.views.some((v) => v.asOf) && (
        <div className="int-bar">
          <div className="int-seg" role="radiogroup" aria-label="As of">
            <span className="seg-label">as of</span>
            {asOf.views.filter((v) => v.asOf).map((v) => (
              <button key={v.id} role="radio" aria-checked={v.id === asOf.current?.id} onClick={() => asOf.onPick(v)} title={when(v.asOf)}>
                {v.label}
              </button>
            ))}
          </div>
        </div>
      )}

      <div className="story-centre">
        {centre ? <div className="board-wrap" key={c?.id}>{centre}</div>
          : shown && shown.nodes.length ? <Stage graph={shown} focus={c?.focus} labels={c?.labels} seed={scene.charCodeAt(0)} />
          : loaded.loading ? <div className="stage-note">Asking the gateway…</div>
          : null}
      </div>

      <aside className="int-card is-on story-card" aria-live="polite">
        <span className="int-card-kind">{scene} · {a?.stack ?? s.team} · as {PERSONAS[persona] ?? persona}</span>
        {body?.stale && <StalePill body={body} />}
        {failed ? (
          <>
            <h2 className="bad">Request failed</h2>
            <p className="lead bad">{failed}</p>
          </>
        ) : c ? (
          <div key={c.id} className="chapter">
            <h2>{c.title}</h2>
            <div className={`lead ${c.tone ?? ''}`}>{c.lead}</div>
            {c.body && <div className="card-body">{c.body}</div>}
            {c.actions && <div className="card-actions">{c.actions}</div>}
          </div>
        ) : (
          <p className="lead">{loaded.loading ? 'Asking the gateway…' : 'Nothing to show.'}</p>
        )}
        {chips && <div className="card-chips">{chips}</div>}
        <div className="int-card-names">
          {details && <button className="pill" onClick={() => setSheet(true)}>Details</button>}
          {r && r.status < 400 && <button className="pill" onClick={() => setDrawer({ title: `Architecture ${scene}: sources and envelope`, result: r })}>Sources</button>}
          {r?.ms != null && <span className="ms">{r.ms} ms</span>}
        </div>
        {n > 0 && (
          <div className="int-card-tour">
            <div className="int-card-bar">
              {playing && <i key={at} className="run" style={{ animationDuration: `${DWELL}s` }}
                onAnimationEnd={() => (at < n - 1 ? setI(at + 1) : setPlaying(false))} />}
            </div>
            <button disabled={at === 0} onClick={() => setI(at - 1)}>Back</button>
            <span>{at + 1} of {n}</span>
            <button onClick={() => setPlaying(!playing)}>{playing ? 'Pause' : 'Play'}</button>
            <button disabled={at === n - 1} onClick={() => setI(at + 1)}>Next</button>
          </div>
        )}
      </aside>

      <div className="hub-hint">Drag · scroll to zoom · ← → step · Space plays · Esc for all architectures</div>

      {sheet && details && (
        <div className="sheet-backdrop" onClick={() => setSheet(false)}>
          <div className="sheet glass" role="dialog" aria-label="Details" onClick={(e) => e.stopPropagation()}>
            <div className="sheet-head">
              <strong>{s.title} · details</strong>
              <button className="close" aria-label="Close" onClick={() => setSheet(false)}>✕</button>
            </div>
            <div className="sheet-body">{details}</div>
          </div>
        </div>
      )}
    </section>
  )
}

function StalePill({ body }: { body: J }) {
  const paused: J[] = (body.sourceWatermarks ?? []).filter((w: J) => w.pausedAt)
  return (
    <div className="stale-pill" role="alert">
      <strong>Stale</strong>
      {paused.length
        ? paused.map((w) => <span key={w.feed}> · feed {w.feed} paused since {when(w.pausedAt)}, {w.pendingEvents} event{w.pendingEvents === 1 ? '' : 's'} waiting</span>)
        : <span> · no source feed applied for this run</span>}
    </div>
  )
}

/** A figure set large on the card or a board. */
export function Figure({ value, label, tone }: { value: ReactNode; label: ReactNode; tone?: 'bad' | 'ok' | 'warn' }) {
  return (
    <div className={`figure ${tone ?? ''}`}>
      <b>{value}</b>
      <span>{label}</span>
    </div>
  )
}

export function Facts({ rows }: { rows: [ReactNode, ReactNode][] }) {
  return (
    <dl className="facts">
      {rows.map(([k, v], i) => (
        <div key={i}><dt>{k}</dt><dd>{v}</dd></div>
      ))}
    </dl>
  )
}
