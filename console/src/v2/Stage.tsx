// The v2 stage: the response's graph drawn as glowing nodes on a dark field. Like the path viewer in v1, it draws only
// what a response contains (graph.ts builds it), capped there and counted. A chapter of the story picks which nodes are
// lit; the rest stay visible but dim, so the eye follows the argument without losing the whole picture.

import { useEffect, useMemo, useRef, useState, type PointerEvent as RPointerEvent } from 'react'
import { COLORS, type Graph } from '../graph'
import { KINDS, TONE, kindOf, tone } from './kinds'
import { bounds, layout } from './layout'

export interface StageProps {
  graph: Graph
  focus?: string[] | null
  labels?: string[] | null
  seed?: number
}

interface View {
  k: number
  x: number
  y: number
}

function lines(n: Graph['nodes'][number]): [string, string] {
  const text = String((n.captions?.[0]?.value as string | undefined) ?? n.caption ?? n.id)
  const [a, ...rest] = text.split('\n')
  return [a, rest.join(' · ')]
}

function ring(color: string | undefined): string | null {
  if (color === COLORS.bad) return TONE.bad
  if (color === COLORS.warn) return TONE.warn
  return null
}

export function Stage({ graph, focus, labels, seed = 7 }: StageProps) {
  const pos = useMemo(() => layout(graph, seed), [graph, seed])
  const box = useMemo(() => bounds(pos.values()), [pos])
  const [hover, setHover] = useState<string | null>(null)
  const [view, setView] = useState<View>({ k: 1, x: 0, y: 0 })
  const drag = useRef<{ x: number; y: number; vx: number; vy: number } | null>(null)
  const svg = useRef<SVGSVGElement>(null)
  useEffect(() => setView({ k: 1, x: 0, y: 0 }), [graph])

  const lit = useMemo(() => (focus && focus.length ? new Set(focus) : null), [focus])
  const named = useMemo(() => {
    if (labels) return new Set(labels)
    if (lit) return lit
    return graph.nodes.length <= 16 ? new Set(graph.nodes.map((n) => n.id)) : new Set<string>()
  }, [labels, lit, graph])
  const kinds = useMemo(() => [...new Set(graph.nodes.map((n) => kindOf(n.id)))].filter((k) => KINDS[k]), [graph])

  function wheel(e: React.WheelEvent) {
    const k = Math.min(3, Math.max(0.5, view.k * (e.deltaY > 0 ? 0.92 : 1.08)))
    setView((v) => ({ ...v, k }))
  }
  function down(e: RPointerEvent) {
    drag.current = { x: e.clientX, y: e.clientY, vx: view.x, vy: view.y }
    ;(e.target as Element).setPointerCapture?.(e.pointerId)
  }
  function move(e: RPointerEvent) {
    if (!drag.current || !svg.current) return
    const scale = box.width / svg.current.clientWidth
    setView((v) => ({ ...v, x: drag.current!.vx + (e.clientX - drag.current!.x) * scale, y: drag.current!.vy + (e.clientY - drag.current!.y) * scale }))
  }

  const cx = box.minX + box.width / 2
  const cy = box.minY + box.height / 2
  const transform = `translate(${cx + view.x} ${cy + view.y}) scale(${view.k}) translate(${-cx} ${-cy})`

  return (
    <div className="stage">
      <svg ref={svg} viewBox={`${box.minX} ${box.minY} ${box.width} ${box.height}`} preserveAspectRatio="xMidYMid meet"
        onWheel={wheel} onPointerDown={down} onPointerMove={move} onPointerUp={() => (drag.current = null)}
        onPointerLeave={() => (drag.current = null)} onDoubleClick={() => setView({ k: 1, x: 0, y: 0 })}>
        <defs>
          {Object.entries(KINDS).map(([k, v]) => (
            <g key={k}>
              <radialGradient id={`halo-${k}`}>
                <stop offset="0%" stopColor={v.color} stopOpacity="0.55" />
                <stop offset="35%" stopColor={v.color} stopOpacity="0.18" />
                <stop offset="100%" stopColor={v.color} stopOpacity="0" />
              </radialGradient>
              <radialGradient id={`core-${k}`}>
                <stop offset="0%" stopColor="#ffffff" />
                <stop offset="55%" stopColor={v.color} />
                <stop offset="100%" stopColor={v.color} stopOpacity="0.85" />
              </radialGradient>
            </g>
          ))}
        </defs>
        <g transform={transform}>
          {graph.rels.map((r) => {
            const a = pos.get(r.from)
            const b = pos.get(r.to)
            if (!a || !b) return null
            const on = !lit || (lit.has(r.from) && lit.has(r.to))
            const mx = (a.x + b.x) / 2 - (b.y - a.y) * 0.12
            const my = (a.y + b.y) / 2 + (b.x - a.x) * 0.12
            const color = tone(r.color as string | undefined)
            const caption = r.caption && r.caption !== r.type ? String(r.caption) : `:${r.type}`
            // a small answer is read whole: its relationships are labelled and moving even before a chapter picks some
            const small = graph.rels.length <= 8
            const showCaption = on && (lit !== null || small)
            return (
              <g key={r.id} className={`st-edge ${on ? 'on' : 'off'}`}>
                <path d={`M${a.x},${a.y} Q${mx},${my} ${b.x},${b.y}`} stroke={color} />
                {on && (lit || small) && <path className="flow" d={`M${a.x},${a.y} Q${mx},${my} ${b.x},${b.y}`} stroke={color} />}
                {showCaption && (
                  <text x={(a.x + 2 * mx + b.x) / 4} y={(a.y + 2 * my + b.y) / 4 - 6} className={`st-edge-label ${caption.startsWith(':') ? 'type' : ''}`}>{caption}</text>
                )}
              </g>
            )
          })}
          {graph.nodes.map((n) => {
            const p = pos.get(n.id)
            if (!p) return null
            const k = KINDS[kindOf(n.id)] ? kindOf(n.id) : 'pipe'
            const muted = Boolean(n.disabled) || n.color === COLORS.muted
            const on = !lit || lit.has(n.id)
            const r = ((n.size as number | undefined) ?? 46) / 4.6
            const edge = ring(n.color as string | undefined)
            const delay = ((p.x - box.minX) / box.width) * 0.9
            const [title, sub] = lines(n)
            const showLabel = named.has(n.id) || hover === n.id
            return (
              <g key={n.id} className={`st-node ${on ? 'on' : 'off'} ${muted ? 'muted' : ''}`} transform={`translate(${p.x} ${p.y})`}
                onPointerEnter={() => setHover(n.id)} onPointerLeave={() => setHover(null)}>
                <g className="pop" style={{ animationDelay: `${delay}s` }}>
                <circle className="halo" r={r * 6.5} fill={muted ? 'none' : `url(#halo-${k})`} />
                {edge && <circle className="ring" r={r + 6} stroke={edge} />}
                {muted && <circle className="ring dashed" r={r + 4} stroke={TONE.muted} />}
                <circle className="core" r={r} fill={muted ? '#2a3146' : `url(#core-${k})`} />
                {showLabel && (
                  <g className="st-label" transform={`translate(0 ${r + 16})`}>
                    <text className="t">{title}</text>
                    {sub && <text className="s" y="14">{sub}</text>}
                  </g>
                )}
                </g>
              </g>
            )
          })}
        </g>
      </svg>
      {kinds.length > 0 && (
        <ul className="legend glass" aria-label="What the colours mean">
          {kinds.map((k) => (
            <li key={k}><i style={{ background: KINDS[k].color, boxShadow: `0 0 8px ${KINDS[k].color}` }} />{KINDS[k].label}</li>
          ))}
          {graph.nodes.some((n) => n.disabled || n.color === COLORS.muted) && <li><i className="hollow" />Outside the answer</li>}
        </ul>
      )}
      {graph.omitted > 0 && <div className="omitted glass">{graph.omitted} more paths not drawn (expansion limit)</div>}
    </div>
  )
}
