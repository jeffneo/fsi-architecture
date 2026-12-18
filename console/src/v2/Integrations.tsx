// Every integration in the catalog, on graph-screen's flat integration map: Neo4j in the middle, the groups that feed
// it on the left, those that read from it on the right, what governs it above and what it runs on below. A status is
// earned by a contract test; the probes below only say whether a running product answered just now, and never change
// a status (README "Acceptance boundary").

import { useEffect, useMemo, useState } from 'react'
import type { J } from '../api'
import { when } from '../format'
import { useApp } from '../state'
import { noteFor } from './Home'
import { IntMap, Note, type MapGroup, type NoteData } from './IntMap'
import { ARCH, GROUPS, SCENE_HUE, STATUS_ORDER, STATUS_TONE, type Area } from './kinds'

const LABELS: Record<Area, string> = {
  in: 'Data in', out: 'Answers out', above: 'Governs the graph', below: 'Runs on',
}

export function Integrations() {
  const { backend, tick, catalog } = useApp()
  const [h, setH] = useState<J | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [status, setStatus] = useState('')
  const [arch, setArch] = useState('')
  const [detail, setDetail] = useState(false)
  const [note, setNote] = useState<NoteData | null>(null)
  useEffect(() => {
    setErr(null)
    backend.integrations().then(setH).catch((e: Error) => setErr(e.message))
  }, [backend, tick])

  const inv: J[] = useMemo(() => h?.inventory ?? [], [h])
  const counts = STATUS_ORDER.map((s) => [s, inv.filter((i) => i.status === s).length] as const).filter(([, n]) => n)
  const used = new Set(arch ? ARCH[arch]?.tids ?? [] : [])

  const groups: MapGroup[] = useMemo(() => {
    const names = [...new Set(inv.map((i) => i.group as string))]
    const out: MapGroup[] = names.map((g) => {
      const meta = GROUPS[g] ?? { area: 'below' as Area, color: '#94a3b8', short: g }
      const mine = inv.filter((i) => i.group === g)
      return {
        key: g,
        title: meta.short,
        sub: `${mine.length}`,
        line: g,
        color: meta.color,
        area: meta.area,
        dim: (!!status && !mine.some((i) => i.status === status)) || (!!arch && !mine.some((i) => used.has(i.id))),
        items: mine.map((i) => ({
          key: i.id,
          name: i.name,
          sub: i.valueToTest ?? `${i.connectionType} · ${i.status}`,
          dot: STATUS_TONE[i.status],
          lensed: (!!status && i.status === status) || used.has(i.id),
          other: (!!status && i.status !== status) || (!!arch && !used.has(i.id)),
          note: noteFor(i),
        })),
      }
    })
    out.push({
      key: 'live', title: 'Running here', sub: h ? `checked ${when(h.checkedAt)}` : '', color: '#94a3b8', area: 'below',
      line: 'A probe says a product answered just now. It never makes an adapter “live verified”.',
      items: (h?.live ?? []).map((p: J) => ({
        key: p.id, name: p.name, sub: p.detail, dot: p.up ? '#34d399' : '#ff5c7a',
        note: { kind: `${p.profile} profile · ${p.up ? `answered in ${p.ms} ms` : 'did not answer'}`, name: p.name, color: p.up ? '#34d399' : '#ff5c7a', lines: [p.detail, p.tids?.length ? `Catalog ${p.tids.join(', ')}` : null].filter(Boolean) },
      })),
    })
    return out
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [inv, h, status, arch])

  return (
    <section className="ints" style={{ ['--lens' as string]: status ? STATUS_TONE[status] : arch ? SCENE_HUE[arch] : '#9bdcff' }}>
      <div className="int-bar">
        <div className="int-seg" role="radiogroup" aria-label="Status">
          <button role="radio" aria-checked={!status} onClick={() => setStatus('')}>Any status</button>
          {counts.map(([s, n]) => (
            <button key={s} role="radio" aria-checked={status === s} onClick={() => setStatus(status === s ? '' : s)}>
              <em className="sdot" style={{ background: STATUS_TONE[s] }} />{s} <small>{n}</small>
            </button>
          ))}
        </div>
        <div className="int-seg" role="radiogroup" aria-label="Detail">
          <button role="radio" aria-checked={!detail} onClick={() => setDetail(false)}>Simplified</button>
          <button role="radio" aria-checked={detail} onClick={() => setDetail(true)}>Detailed</button>
        </div>
        <select className="int-select" value={arch} onChange={(e) => setArch(e.target.value)} aria-label="Lens: an architecture">
          <option value="">Any architecture</option>
          {catalog.scenes.map((s) => <option key={s.id} value={s.id}>{s.id} · {ARCH[s.id]?.stack ?? s.title}</option>)}
        </select>
      </div>
      {err && <div className="v2-banner glass">{err}</div>}
      {h ? (
        <IntMap groups={groups} detailed={detail} labels={LABELS} onNote={setNote}
          core={{ title: 'Neo4j', sub: <>{inv.length} integrations · {inv.filter((i) => i.status === 'live verified').length} live verified</> }} />
      ) : !err && <div className="stage-note">Checking what is running…</div>}
      <Note note={note} />
      <div className="hub-hint">Hover a name for what it does and what it must prove · a status is earned by a contract test, never by a probe</div>
    </section>
  )
}
