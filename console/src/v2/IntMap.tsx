// The flat map, after graph-screen's integration map: Neo4j in the middle, what feeds it on the left, what reads
// its answers on the right, what governs it above and what it runs on below, each group a card of names joined to
// the core by a wire whose dashes run the way the data goes. Shared by the home page's Map and the integrations page.

import { useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import type { Area } from './kinds'
import { Logo } from './Logo'

export interface NoteData {
  kind: string
  name: string
  color: string
  lines: ReactNode[]
}

export interface MapItem {
  key: string
  name: string
  sub?: ReactNode
  /** A small dot before the name (a status or a probe). */
  dot?: string
  lensed?: boolean
  other?: boolean
  note?: NoteData
}

export interface MapGroup {
  key: string
  title: string
  sub?: string
  line?: ReactNode
  color: string
  area: Area
  items: MapItem[]
  action?: { label: string; onClick: () => void }
  dim?: boolean
}

const AREAS: [Area, string][] = [['above', ''], ['in', ''], ['out', ''], ['below', '']]

/** The hover note, bottom left: what one name is and what it is for. */
export function Note({ note }: { note: NoteData | null }) {
  return (
    <div className={`int-note ${note ? 'is-on' : ''}`} style={{ ['--c' as string]: note?.color }}>
      {note && (
        <>
          <span>{note.kind}</span>
          <b>{note.name}</b>
          {note.lines.map((l, i) => <p key={i}>{l}</p>)}
        </>
      )}
    </div>
  )
}

export function IntMap({ groups, detailed, core, labels, onNote }: {
  groups: MapGroup[]
  detailed: boolean
  core: { title: string; sub: ReactNode }
  labels: Record<Area, string>
  onNote: (n: NoteData | null) => void
}) {
  const box = useRef<HTMLDivElement>(null)
  const [wires, setWires] = useState<{ key: string; d: string; color: string; out: boolean; dim?: boolean }[]>([])
  const [size, setSize] = useState({ w: 0, h: 0 })

  useLayoutEffect(() => {
    const el = box.current
    if (!el) return
    const draw = () => {
      const base = el.getBoundingClientRect()
      const coreEl = el.querySelector('.imap-core')
      if (!coreEl) return
      const c = coreEl.getBoundingClientRect()
      const cx = c.left + c.width / 2 - base.left + el.scrollLeft
      const cy = c.top + c.height / 2 - base.top + el.scrollTop
      const out: typeof wires = []
      el.querySelectorAll<HTMLElement>('.imap-group').forEach((g) => {
        const r = g.getBoundingClientRect()
        const area = g.dataset.area as Area
        const gx = r.left - base.left + el.scrollLeft
        const gy = r.top - base.top + el.scrollTop
        let x1: number, y1: number, x2: number, y2: number
        if (area === 'in') [x1, y1, x2, y2] = [gx + r.width, gy + r.height / 2, cx - c.width / 2, cy]
        else if (area === 'out') [x1, y1, x2, y2] = [gx, gy + r.height / 2, cx + c.width / 2, cy]
        else if (area === 'above') [x1, y1, x2, y2] = [gx + r.width / 2, gy + r.height, cx, cy - c.height / 2]
        else [x1, y1, x2, y2] = [gx + r.width / 2, gy, cx, cy + c.height / 2]
        const vertical = area === 'above' || area === 'below'
        const k = vertical ? (y2 - y1) * 0.5 : (x2 - x1) * 0.5
        const d = vertical
          ? `M${x1},${y1} C${x1},${y1 + k} ${x2},${y2 - k} ${x2},${y2}`
          : `M${x1},${y1} C${x1 + k},${y1} ${x2 - k},${y2} ${x2},${y2}`
        out.push({ key: g.dataset.key!, d, color: g.dataset.color!, out: area === 'out' || area === 'below', dim: g.classList.contains('is-dim') })
      })
      setWires(out)
      setSize({ w: el.scrollWidth, h: el.scrollHeight })
    }
    draw()
    const ro = new ResizeObserver(draw)
    ro.observe(el)
    el.querySelectorAll('.imap-group, .imap-core').forEach((g) => ro.observe(g))
    return () => ro.disconnect()
  }, [groups, detailed])

  return (
    <div className={`imap ${detailed ? 'is-detailed' : ''}`} ref={box}>
      <svg className="imap-wires" width={size.w} height={size.h}>
        {wires.map((w) => (
          <path key={w.key} d={w.d} className={`imap-wire ${w.out ? 'flow-out' : ''} ${w.dim ? 'dim' : ''}`} style={{ ['--c' as string]: w.color }} />
        ))}
      </svg>
      <div className="imap-grid">
        {AREAS.map(([area]) => {
          const mine = groups.filter((g) => g.area === area)
          if (!mine.length) return null
          return (
            <div key={area} className={`imap-area imap-${area}`}>
              <h6>{labels[area]}</h6>
              <div className="imap-row">
                {mine.map((g) => (
                  <section key={g.key} className={`imap-group ${g.dim ? 'is-dim' : ''}`} data-area={area} data-key={g.key} data-color={g.color}
                    style={{ ['--c' as string]: g.color }}>
                    <header>
                      <b>{g.title}</b>
                      {g.sub && <small>{g.sub}</small>}
                      {g.action && <button onClick={g.action.onClick}>{g.action.label}</button>}
                    </header>
                    {g.line && <i hidden={!detailed}>{g.line}</i>}
                    <ul>
                      {g.items.map((x) => (
                        <li key={x.key} className={`${x.lensed ? 'is-lensed' : ''} ${x.other ? 'is-other' : ''}`}
                          onPointerEnter={() => x.note && onNote(x.note)} onPointerLeave={() => onNote(null)}>
                          {x.dot && <em className="sdot" style={{ background: x.dot }} />}{x.name}
                          {x.sub && <small>{x.sub}</small>}
                        </li>
                      ))}
                    </ul>
                  </section>
                ))}
              </div>
            </div>
          )
        })}
        <div className="imap-core">
          <Logo size={86} />
          <b>{core.title}</b>
          <small>{core.sub}</small>
        </div>
      </div>
    </div>
  )
}
