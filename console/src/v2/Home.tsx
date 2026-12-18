// The architectures home, after graph-screen's integrations home: Neo4j in the middle, and round it the seven
// architectures, each drawn as it is used and laid out by which way its data goes (sources feeding the graph on the
// left, consumers of its answers on the right, the definitions and entitlements that govern it above, the services
// it runs on below, probed just now). Lanes of light run between each and the graph.
//
// It opens Simplified: the renderings and each architecture's name. Detailed adds what each is for and the gateway
// call riding its lane. Click one to fly to it: the rest all but vanish and a card beside it says what it decides.
// The guided tour (the README's walkthrough) flies to each step in turn. Map turns it all into a flat diagram.
// A system lens lights the architectures that use one product.

import { useEffect, useMemo, useRef, useState, type CSSProperties } from 'react'
import type { J, RunbookStep, SceneDef } from '../api'
import { PERSONAS } from '../format'
import { useApp } from '../state'
import { ART } from './Art'
import { IntMap, Note, type MapGroup, type NoteData } from './IntMap'
import { ARCH, SCENE_HUE, STATUS_TONE, type Area } from './kinds'
import { Logo } from './Logo'

const W = 1600
const H = 1000
const HUB: [number, number] = [800, 470]
/** Where each architecture stands in the 1600 × 1000 field. */
const POS: Record<string, [number, number]> = {
  A: [250, 300], B: [215, 585], C: [330, 790], E: [1350, 320], D: [1370, 640], G: [560, 120], F: [1050, 120],
}
const SIDES: { area: Area; text: string; at: [number, number] }[] = [
  { area: 'in', text: 'Data in →', at: [70, 470] },
  { area: 'out', text: '→ Answers out', at: [1530, 470] },
  { area: 'above', text: 'Definitions and access', at: [800, 28] },
  { area: 'below', text: 'Runs on · checked just now', at: [850, 958] },
]
const AREA_LABELS: Record<Area, string> = {
  in: 'Data in', out: 'Answers out', above: 'Definitions and access', below: 'Runs on · checked just now',
}
const CARD = 360
/** The README's failure-injection steps carry no architecture of their own. */
const INJECTED = new Set(['filing-removed', 'paused'])
const DWELL = 16

type Inv = Map<string, J>

function useIntegrations(): { inv: Inv; live: J[] } {
  const { backend, tick } = useApp()
  const [h, setH] = useState<J | null>(null)
  useEffect(() => {
    backend.integrations().then(setH).catch(() => setH(null))
  }, [backend, tick])
  return useMemo(() => ({
    inv: new Map<string, J>((h?.inventory ?? []).map((x: J) => [x.id, x])),
    live: h?.live ?? [],
  }), [h])
}

export function noteFor(x: J): NoteData {
  return {
    kind: `${x.id} · ${x.connectionType} · ${x.status}`,
    name: x.name,
    color: STATUS_TONE[x.status] ?? '#8d98b5',
    lines: [x.valueToTest, x.discovery && <i>{x.discovery}</i>, x.dataAndFormat && <code>{x.dataAndFormat}</code>].filter(Boolean),
  }
}

/** A lane: several fine strands fanning from an architecture to the graph, with light running along them. */
function Lane({ id, from, to, color, out, words, dim, on }: {
  id: string; from: [number, number]; to: [number, number]; color: string; out: boolean; words: string[]; dim: boolean; on: boolean
}) {
  const [x1, y1] = out ? to : from
  const [x2, y2] = out ? from : to
  const dx = x2 - x1
  const dy = y2 - y1
  const len = Math.hypot(dx, dy)
  const px = -dy / len
  const py = dx / len
  const strands = [-2, -1, 0, 1, 2].map((k) => {
    const s = k * 16
    const c1 = [x1 + dx * 0.35 + px * s * 1.6, y1 + dy * 0.35 + py * s * 1.6 - 30]
    const c2 = [x1 + dx * 0.72 + px * s * 0.5, y1 + dy * 0.72 + py * s * 0.5 - 20]
    return `M${x1 + px * s * 0.6},${y1 + py * s * 0.6} C${c1[0]},${c1[1]} ${c2[0]},${c2[1]} ${x2},${y2}`
  })
  const grad = `lane-${id}`
  return (
    <g className={`lane ${dim ? 'dim' : ''} ${on ? 'on' : ''}`} style={{ ['--c' as string]: color }}>
      <defs>
        <linearGradient id={grad} gradientUnits="userSpaceOnUse" x1={x1} y1={y1} x2={x2} y2={y2}>
          <stop offset="0" stopColor={out ? '#dfe7ff' : color} stopOpacity={out ? 0.7 : 0.15} />
          <stop offset="0.5" stopColor={color} stopOpacity="0.6" />
          <stop offset="1" stopColor={out ? color : '#dfe7ff'} stopOpacity={out ? 0.15 : 0.8} />
        </linearGradient>
      </defs>
      {strands.map((d, k) => (
        <g key={k}>
          <path id={`${grad}-${k}`} d={d} stroke={`url(#${grad})`} className="strand" />
          {[0, 1, 2].map((p) => (
            <circle key={p} r={k === 2 ? 3 : 2.2} className="spark-dot" fill={p === 1 ? '#fff' : color}>
              <animateMotion dur={`${3.2 + k * 0.45}s`} begin={`${-(p * 1.3 + k * 0.7)}s`} repeatCount="indefinite">
                <mpath href={`#${grad}-${k}`} />
              </animateMotion>
            </circle>
          ))}
        </g>
      ))}
      {words.map((w, k) => (
        <g key={w} className="lane-word">
          <rect x={-(w.length * 3.3 + 8)} y="-10" width={w.length * 6.6 + 16} height="20" rx="6" />
          <text textAnchor="middle" y="4">{w}</text>
          <animateMotion dur="7s" begin={`${-k * 3.5}s`} repeatCount="indefinite">
            <mpath href={`#${grad}-2`} />
          </animateMotion>
        </g>
      ))}
    </g>
  )
}

/** The polar grid far below. */
function Floor() {
  const rings = [180, 330, 480, 630, 780, 930]
  return (
    <g className="floor">
      {rings.map((r) => <ellipse key={r} cx={HUB[0]} cy={935} rx={r} ry={r * 0.13} />)}
      {Array.from({ length: 16 }, (_, i) => {
        const a = (i / 16) * Math.PI * 2
        return <line key={i} x1={HUB[0]} y1={935} x2={HUB[0] + Math.cos(a) * 930} y2={935 + Math.sin(a) * 930 * 0.13} />
      })}
    </g>
  )
}

function useBox(ref: React.RefObject<HTMLElement | null>) {
  const [box, setBox] = useState({ w: 1200, h: 800 })
  useEffect(() => {
    const el = ref.current
    if (!el) return
    const ro = new ResizeObserver(() => setBox({ w: el.clientWidth, h: el.clientHeight }))
    ro.observe(el)
    return () => ro.disconnect()
  }, [ref])
  return box
}

interface Tour { i: number; paused: boolean }

function probeNote(p: J): NoteData {
  return { kind: `${p.profile} profile · ${p.up ? `answered in ${p.ms} ms` : 'did not answer'}`, name: p.name, color: p.up ? '#34d399' : '#ff5c7a', lines: [p.detail] }
}

export function Home({ tourAtStart = false }: { tourAtStart?: boolean }) {
  const { catalog, status, backend, refresh } = useApp()
  const { inv, live } = useIntegrations()
  const [focus, setFocus] = useState<string | null>(null)
  const [detail, setDetail] = useState(false)
  const [view, setView] = useState<'hub' | 'map'>('hub')
  const [lens, setLens] = useState('')
  const [tour, setTour] = useState<Tour | null>(tourAtStart ? { i: 0, paused: false } : null)
  const [note, setNote] = useState<NoteData | null>(null)
  const [tilt, setTilt] = useState<[number, number]>([0, 0])
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const root = useRef<HTMLElement>(null)
  const box = useBox(root)
  const steps = catalog.runbook
  const step: RunbookStep | undefined = tour ? steps[tour.i] : undefined
  const shown = step?.scene ?? focus
  const scenes = catalog.scenes

  useEffect(() => setTour(tourAtStart ? { i: 0, paused: false } : null), [tourAtStart])
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).closest('input, select, textarea')) return
      if (e.key === 'Escape') {
        setTour(null)
        setFocus(null)
      } else if (tour && e.key === 'ArrowRight') setTour({ i: Math.min(steps.length - 1, tour.i + 1), paused: tour.paused })
      else if (tour && e.key === 'ArrowLeft') setTour({ i: Math.max(0, tour.i - 1), paused: tour.paused })
    }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  }, [tour, steps.length])

  const lensUsers = useMemo(() => new Set(lens ? Object.entries(ARCH).filter(([, a]) => a.tids.includes(lens)).map(([k]) => k) : []), [lens])
  const lensOptions = useMemo(() => {
    const ids = [...new Set(Object.values(ARCH).flatMap((a) => a.tids))]
    return ids.map((id) => [id, inv.get(id)?.name ?? id] as const).sort((a, b) => a[1].localeCompare(b[1]))
  }, [inv])

  // The camera: the whole field fitted to the window, or one architecture brought close, left of the card.
  const s0 = Math.min(box.w / W, (box.h - 70) / H)
  const room = box.w > 900 ? CARD : 0
  let s = s0
  let tx = (box.w - W * s0) / 2
  let ty = (box.h - H * s0) / 2 + 18
  if (shown && POS[shown]) {
    s = Math.min(s0 * 2.1, (box.w - room) / 820)
    tx = (box.w - room) / 2 - POS[shown][0] * s
    ty = box.h / 2 + 30 - POS[shown][1] * s
  }
  const world: CSSProperties = { transform: `translate(${tx}px, ${ty}px) scale(${s})` }
  const tiltStyle: CSSProperties = shown ? {} : { transform: `rotateX(${tilt[1]}deg) rotateY(${tilt[0]}deg)` }

  async function setUpAndOpen() {
    if (!step) return
    setErr(null)
    if (status?.state !== step.state) {
      setBusy(true)
      try {
        await backend.control(`state/${step.state}`)
        refresh()
      } catch (e) {
        setErr((e as Error).message)
        return
      } finally {
        setBusy(false)
      }
    }
    window.location.hash = `#/scene/${step.scene}`
  }

  const open = (id: string) => {
    setTour(null)
    setFocus(id)
  }

  const mapGroups: MapGroup[] = useMemo(() => [
    ...scenes.map((sc): MapGroup => {
      const a = ARCH[sc.id]
      return {
        key: sc.id,
        title: `${sc.id} · ${a?.stack ?? sc.title}`,
        sub: sc.team,
        line: sc.decision,
        color: SCENE_HUE[sc.id],
        area: a?.area ?? 'in',
        dim: !!lens && !lensUsers.has(sc.id),
        action: { label: 'Step through →', onClick: () => (window.location.hash = `#/scene/${sc.id}`) },
        items: (a?.tids ?? []).map((t) => {
          const x = inv.get(t)
          return {
            key: t,
            name: x?.name ?? t,
            sub: x?.valueToTest ?? x?.status,
            dot: x ? STATUS_TONE[x.status] : undefined,
            lensed: t === lens,
            note: x ? noteFor(x) : undefined,
          }
        }),
      }
    }),
    {
      key: 'live', title: 'Running here', sub: 'probed just now', color: '#94a3b8', area: 'below',
      items: live.map((p) => ({ key: p.id, name: p.name, sub: p.detail, dot: p.up ? '#34d399' : '#ff5c7a', note: probeNote(p) })),
    },
  ], [scenes, inv, live, lens, lensUsers])

  return (
    <section className={`hub ${shown ? 'has-focus' : ''} ${detail ? 'is-detailed' : ''}`} ref={root}
      onPointerMove={(e) => {
        if (shown || view !== 'hub') return
        const r = root.current!.getBoundingClientRect()
        setTilt([((e.clientX - r.left) / r.width - 0.5) * 4, -((e.clientY - r.top) / r.height - 0.5) * 3])
      }}>
      <div className="int-bar">
        <button className={`int-tour-btn ${tour ? 'is-on' : ''}`} onClick={() => (tour ? setTour(null) : (setView('hub'), setFocus(null), setTour({ i: 0, paused: false })))}>
          {tour ? '■ End tour' : '▶ Guided tour'}
        </button>
        <div className="int-seg" role="radiogroup" aria-label="View">
          {(['hub', 'map'] as const).map((v) => (
            <button key={v} role="radio" aria-checked={view === v} onClick={() => (setView(v), setTour(null), setFocus(null))}>{v === 'hub' ? 'Hub' : 'Map'}</button>
          ))}
        </div>
        <div className="int-seg" role="radiogroup" aria-label="Detail">
          <button role="radio" aria-checked={!detail} onClick={() => setDetail(false)}>Simplified</button>
          <button role="radio" aria-checked={detail} onClick={() => setDetail(true)}>Detailed</button>
        </div>
        <select className="int-select" value={lens} onChange={(e) => setLens(e.target.value)} aria-label="Lens: a product">
          <option value="">Any system</option>
          {lensOptions.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
        </select>
      </div>

      {view === 'map' ? (
        <IntMap groups={mapGroups} detailed={detail} labels={AREA_LABELS} onNote={setNote}
          core={{ title: 'Neo4j', sub: <>Northstar Bank’s connected graph · run {catalog.run}</> }} />
      ) : (
        <div className="hub-tilt" style={tiltStyle}>
          <div className="hub-world" style={world}>
            <svg className="hub-svg" viewBox={`0 0 ${W} ${H}`} width={W} height={H}>
              <defs>
                <radialGradient id="hub-halo">
                  <stop offset="0" stopColor="#4581c3" stopOpacity="0.55" />
                  <stop offset="0.35" stopColor="#4581c3" stopOpacity="0.16" />
                  <stop offset="1" stopColor="#4581c3" stopOpacity="0" />
                </radialGradient>
              </defs>
              <Floor />
              <circle cx={HUB[0]} cy={HUB[1]} r="300" fill="url(#hub-halo)" className="hub-halo" />
              {scenes.map((sc) => {
                const a = ARCH[sc.id]
                const p = POS[sc.id]
                if (!a || !p) return null
                const ang = Math.atan2(p[1] - HUB[1], p[0] - HUB[0])
                const socket: [number, number] = [HUB[0] + Math.cos(ang) * 120, HUB[1] + Math.sin(ang) * 105]
                const end: [number, number] = [p[0] - Math.cos(ang) * 90, p[1] - Math.sin(ang) * 70]
                const dim = (!!shown && shown !== sc.id) || (!!lens && !lensUsers.has(sc.id))
                return (
                  <Lane key={sc.id} id={sc.id} from={end} to={socket} color={SCENE_HUE[sc.id]} out={a.area === 'out'}
                    words={detail ? sc.views.filter((v) => !v.mutates).map((v) => `${v.method} ${v.path.split('?')[0]}`).filter((w, k, all) => all.indexOf(w) === k).slice(0, 2) : []}
                    dim={dim} on={shown === sc.id} />
                )
              })}
              {live.length > 0 && (
                <Lane id="live" from={[850, 875]} to={[HUB[0], HUB[1] + 115]} color="#94a3b8" out words={[]} dim={!!shown} on={false} />
              )}
              {SIDES.map((x) => (
                <text key={x.area} className={`int-side side-${x.area}`} x={x.at[0]} y={x.at[1]} textAnchor="middle">{x.text}</text>
              ))}
            </svg>

            <div className="hub-core" style={{ left: HUB[0], top: HUB[1] }}>
              <Logo size={190} />
              <div className="hub-name"><b>Neo4j</b><small>Northstar Bank’s connected graph · run {catalog.run}</small></div>
            </div>

            {scenes.map((sc) => {
              const p = POS[sc.id]
              const Art = ART[sc.id]
              if (!p) return null
              const on = shown === sc.id
              const faded = (!!shown && !on) || (!!lens && !lensUsers.has(sc.id))
              return (
                <div key={sc.id} className={`kind area-${ARCH[sc.id]?.area} ${on ? 'on' : ''} ${faded ? 'faded' : ''} ${lens && lensUsers.has(sc.id) ? 'lensed' : ''}`}
                  style={{ left: p[0], top: p[1], ['--c' as string]: SCENE_HUE[sc.id] }}
                  onClick={() => open(sc.id)}>
                  <div className="kind-art">{Art && <Art />}</div>
                  <button className="int-hub" onClick={(e) => (e.stopPropagation(), open(sc.id))}>
                    <b>{sc.id} · {ARCH[sc.id]?.stack ?? sc.title}</b>
                    <i hidden={!detail}>{ARCH[sc.id]?.need}: {sc.decision}</i>
                  </button>
                </div>
              )
            })}

            {live.length > 0 && (
              <div className={`probes ${shown ? 'faded' : ''}`} style={{ left: 850, top: 905 }}>
                {live.map((p) => (
                  <div key={p.id} className={`probe ${p.up ? 'up' : 'down'}`} onPointerEnter={() => setNote(probeNote(p))} onPointerLeave={() => setNote(null)}>
                    <span className="rack"><i /><i /><i /></span>
                    <em />{p.name.replace(/ \(.*\)$/, '')}
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {focus && !tour && view === 'hub' && (
        <button className="int-back" onClick={() => setFocus(null)}>
          <span>← All architectures</span><b>{focus} · {ARCH[focus]?.stack}</b>
        </button>
      )}

      {view === 'hub' && shown && (
        <Card key={tour ? `t${tour.i}` : shown} scene={scenes.find((x) => x.id === shown)!} inv={inv} lens={lens} onNote={setNote}
          step={step} tour={tour} steps={steps.length} state={status?.state} busy={busy} err={err}
          onTour={setTour} onOpen={step ? setUpAndOpen : () => (window.location.hash = `#/scene/${shown}`)} />
      )}

      <Note note={note} />
      <div className="hub-hint">
        {view === 'map' ? 'Hover a name for what it does · “Step through” opens an architecture'
          : tour ? '← → step · Esc ends the tour'
          : shown ? 'Hover a product for what it does · Esc for all architectures'
          : 'Click an architecture to see it at work · the lanes run the way its data goes'}
      </div>
    </section>
  )
}

function Card({ scene, inv, lens, onNote, step, tour, steps, state, busy, err, onTour, onOpen }: {
  scene: SceneDef
  inv: Inv
  lens: string
  onNote: (n: NoteData | null) => void
  step?: RunbookStep
  tour: Tour | null
  steps: number
  state?: string
  busy: boolean
  err: string | null
  onTour: (t: Tour | null) => void
  onOpen: () => void
}) {
  const a = ARCH[scene.id]
  const injected = step && INJECTED.has(step.state)
  const persona = scene.personas.map((p) => PERSONAS[p] ?? p).join(', ')
  return (
    <aside className="int-card is-on" style={{ ['--c' as string]: SCENE_HUE[scene.id] }} aria-live="polite">
      {step ? (
        <>
          <span className="int-card-kind">{injected ? 'Failure injection' : `Architecture ${scene.id}`} · {a?.stack}</span>
          <h2>{step.action}</h2>
          <p>{step.sees}.</p>
          <ul>
            <li className="ask">{step.ask}</li>
            <li>Needs state <span className={`state ${state === step.state ? 'ok' : ''}`}>{step.state}</span>{step.needs ? ` · ${step.needs}` : ''}</li>
          </ul>
        </>
      ) : (
        <>
          <span className="int-card-kind">Architecture {scene.id} · {scene.team}</span>
          <h2>{scene.title}</h2>
          <p>{scene.decision}</p>
          <ul>
            <li>{a?.need}, with {a?.stack}.</li>
            <li>As {persona}: {scene.views.filter((v) => !v.mutates).map((v) => v.label).join(' · ')}</li>
          </ul>
        </>
      )}
      <div className="int-card-names">
        {(a?.tids ?? []).map((t) => {
          const x = inv.get(t)
          return (
            <span key={t} className={t === lens ? 'is-lensed' : ''} onPointerEnter={() => x && onNote(noteFor(x))} onPointerLeave={() => onNote(null)}>
              {x && <em className="sdot" style={{ background: STATUS_TONE[x.status] }} />}{x?.name ?? t}
            </span>
          )
        })}
      </div>
      <p className="int-card-use"><b>Asks the gateway</b> <code>{scene.views[0]?.method} {scene.views[0]?.path.split('?')[0]}</code></p>
      {err && <p className="bad">{err}</p>}
      <div className="int-card-go">
        <button className="primary" onClick={onOpen} disabled={busy}>
          {busy ? 'Setting up…' : step && state !== step.state ? `Set up “${step.state}” and open →` : 'Step through it →'}
        </button>
      </div>
      {tour && (
        <div className="int-card-tour">
          <div className="int-card-bar">
            <i key={tour.i} style={{ animationDuration: `${DWELL}s`, animationPlayState: tour.paused ? 'paused' : 'running' }}
              onAnimationEnd={() => (tour.i < steps - 1 ? onTour({ i: tour.i + 1, paused: false }) : onTour({ ...tour, paused: true }))} />
          </div>
          <button disabled={tour.i === 0} onClick={() => onTour({ i: tour.i - 1, paused: tour.paused })}>Back</button>
          <span>{tour.i + 1} of {steps}</span>
          <button onClick={() => onTour({ ...tour, paused: !tour.paused })}>{tour.paused ? 'Play' : 'Pause'}</button>
          <button disabled={tour.i === steps - 1} onClick={() => onTour({ i: tour.i + 1, paused: tour.paused })}>Next</button>
        </div>
      )}
    </aside>
  )
}
