import type { J } from '../api'
import { BaselineBody, Frame, Stat, Table } from '../components'
import { controllers, party, pct } from '../format'
import { useApp, useBaseline, useView, useViews, type Loaded } from '../state'
import { ControlButton } from './controls'
import { Answer } from './SceneE'

function atBps(e: J | undefined): string {
  if (!e) return '…'
  const g = (e.groups ?? []).find((x: J) => x.groupId === 'AT')
  const d = (e.disputed ?? []).find((x: J) => x.groupId === 'AT')
  return `${pct(g?.bps)}${d ? ` + ${pct(d.bps)} disputed` : ''}`
}

function Column({ v, exposure, control, ask, metric }: { v: string; exposure: Loaded; control: Loaded; ask: Loaded; metric: J | undefined }) {
  const e = exposure.result?.body
  const c = control.result?.body
  const a = ask.result?.body
  const d = e?.definition
  return (
    <div className="defcol">
      <h3>{v} <span className={`chip ${d?.status === 'approved' ? 'ok' : 'warn'}`}>{d?.status ?? '…'}</span></h3>
      <p className="note">{d?.summary}</p>
      <div className="stats">
        <Stat label="C · Atlas group in FUND1 (graph)" value={atBps(e)} tone={e?.breaches?.includes('AT') ? 'bad' : undefined} />
        <Stat label="BI export · MetricFlow outside Neo4j" value={metric ? pct(metric.groups.find((g: J) => g.groupId === 'AT')?.bps) : '…'}
          tone={metric ? (metric.matchesGraph ? 'ok' : 'bad') : undefined} note={metric ? (metric.matchesGraph ? 'matches the graph' : 'DIFFERS from the graph') : ''} />
        <Stat label="B · who controls CO" value={c ? controllers(c).map(party).join(', ') || 'Nobody' : '…'}
          note={c ? `control path: ${c.controlPaths.map((p: string[]) => p.join(' → ')).join('; ')}` : ''} />
      </div>
      {a && <Answer body={a} compact />}
    </div>
  )
}

export function SceneG() {
  const { status } = useApp()
  const views = useViews('G')
  const by = (id: string) => views.find((v) => v.id === id)
  const diff = useView(by('g.diff'))
  const e1 = useView(by('g.exposure.1'))
  const e2 = useView(by('g.exposure.2'))
  const c1 = useView(by('g.control.1'))
  const c2 = useView(by('g.control.2'))
  const a1 = useView(by('g.ask.1'))
  const a2 = useView(by('g.ask.2'))
  // The external metric runs in the baseline job (adapters/T82_ossie/metric.py); it is the BI side of the comparison,
  // so it is fetched with the screen, not only behind the baseline toggle.
  const { showBaseline } = useApp()
  const base = useBaseline('G')
  const ext = base.result?.body?.externalMetric
  const d = diff.result?.body
  return (
    <Frame scene="G" persona="portfolio_risk" loaded={diff}
      tools={
        <>
          <span className="chip">As of June 3, 2026</span>
          {!status?.correctionApplied && (
            <>
              <span className="note">On the seeded run nothing moves.</span>
              <ControlButton op="correct" label="Apply the B correction" />
            </>
          )}
          {!showBaseline && <span className="note">Turn on the baseline to load the MetricFlow figures and the manual change.</span>}
        </>
      }
      baseline={
        <BaselineBody loaded={base}>
          {(x: J) => (
            <>
              <p className="method">{x.baseline.method}</p>
              <div className="stats">
                <Stat label="Systems touched" value={x.baseline.systemsTouched} />
                <Stat label="Hand edits" value={x.baseline.edits} />
                <Stat label="Figures that disagreed on the way" value={x.baseline.mismatchedFigures} tone={x.baseline.mismatchedFigures ? 'bad' : undefined} />
              </div>
              <Table rows={x.baseline.steps} rowKey={(s) => s.after ?? 'before'}
                cols={[{ key: 'after', label: 'After', render: (s) => s.after ?? 'before any edit' },
                       ...['sql', 'bi', 'cypher'].map((k) => ({ key: k, label: k.toUpperCase(), num: true, render: (s: J) => pct(s['AT bps'][k]) }))]} />
            </>
          )}
        </BaselineBody>
      }>
      {d && (
        <>
          <div className="defs">
            <Column v="cf-control@1" exposure={e1} control={c1} ask={a1} metric={ext?.['cf-control@1']} />
            <Column v="cf-control@2" exposure={e2} control={c2} ask={a2} metric={ext?.['cf-control@2']} />
          </div>
          <h3>What one definition change moves (GET /ontology/diff)</h3>
          <Table rows={d.results} rowKey={(r) => r.scene}
            cols={[{ key: 'scene', label: 'Architecture' }, { key: 'moved', label: 'Moved', render: (r) => (r.moved ? <span className="bad">moved</span> : 'no') },
                   { key: 'toolsReadingDefinition', label: 'Tools that read the definition', render: (r) => r.toolsReadingDefinition.join(', ') || '–' },
                   { key: 'note', label: 'Why' }]} />
          <div className="two">
            <div>
              <h3>Changed in the Ossie documents</h3>
              <ul className="notes">
                {Object.entries(d.changes as J).map(([k, v]) => (
                  <li key={k}><strong>{k}</strong>: {(v as J[]).map((x) => x.name).join(', ') || 'none'}</li>
                ))}
              </ul>
            </div>
            <div>
              <h3>Provenance</h3>
              <ul className="notes">
                <li>{d.from.definitionId} approved by {d.from.approvedBy}; {d.to.definitionId} proposed by {d.to.proposedBy}</li>
                <li>Ossie {d.ossie.spec} ({d.ossie.ossie}); converter {d.ossie.converter}</li>
                <li>Lossy conversions recorded: {Object.values(d.exclusions?.lossyConversions ?? {}).map((x) => (x as J[]).length).join(' / ')} elements</li>
              </ul>
            </div>
          </div>
        </>
      )}
    </Frame>
  )
}
