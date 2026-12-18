import { useMemo, useState } from 'react'
import type { J, ViewDef } from '../api'
import { AsOfClock, BaselineBody, Frame, PathViewer, Stat, Table } from '../components'
import { money, pct, when } from '../format'
import { incident } from '../graph'
import { useBaseline, useView, useViews } from '../state'

export function SceneF() {
  const views = useViews('F')
  const [view, setView] = useState<ViewDef | undefined>(undefined)
  const current = view ?? views[0]
  const loaded = useView(current)
  const base = useBaseline('F')
  const b = loaded.result?.body
  const graph = useMemo(() => (b ? incident(b) : null), [b])
  const [bad, good] = b?.versions ?? []
  const advisers: J[] = b ? [...b.advisers.authorized.map((a: J) => ({ ...a, kind: 'notify' })), ...b.advisers.exposureWindowOnly.map((a: J) => ({ ...a, kind: 'window' }))] : []
  return (
    <Frame scene="F" persona="data_platform" loaded={loaded}
      tools={<AsOfClock views={views} current={current} onPick={setView} />}
      baseline={
        <BaselineBody loaded={base}>
          {(x: J) => (
            <>
              <p className="method">{x.baseline.method}</p>
              <div className="stats">
                <Stat label="Calls" value={x.baseline.calls} note={`${Math.round(x.baseline.ms)} ms`} />
                <Stat label="Overstatement found" value={money(x.baseline.overstatementMinor)} />
                <Stat label="Reports found" value={x.baseline.reports.length} tone={x.baseline.reports.length ? undefined : 'bad'} />
              </div>
              <p className="note">Sources: {Object.entries(x.baseline.via).map(([k, v]) => `${k} via ${v}`).join('; ')}.</p>
              <h3>What the separate checks missed</h3>
              <Table rows={Object.entries(x.baseline.missed).map(([k, v]) => ({ k, v: (v as string[]).join(', ') }))} rowKey={(r) => r.k}
                cols={[{ key: 'k', label: 'Dependency' }, { key: 'v', label: 'Missed' }]} empty="Nothing missed" />
              <p className="note">Dependency coverage overall: {JSON.stringify(x.dependencyCoverage)}</p>
            </>
          )}
        </BaselineBody>
      }>
      {b && graph && (
        <>
          <div className="stats">
            <Stat label="Overstatement" value={money(b.overstatementMinor, b.currency)} tone="bad"
              note={`${b.priceId} on ${b.securityId}: ${money(bad?.priceMinor / 10 ** (bad?.priceScale - 2), b.currency)} → ${money(good?.priceMinor / 10 ** (good?.priceScale - 2), b.currency)}`} />
            <Stat label="Bad price was live" value={`${when(b.exposureWindow.from)}`} note={`until ${when(b.exposureWindow.to)}`} />
            <Stat label="Reports affected" value={b.reports.length} note={b.reports.map((r: J) => r.name).join(', ')} />
            <Stat label="People to notify" value={b.advisers.authorized.length}
              note={`${b.advisers.exposureWindowOnly.length} more saw it but have no access now`} />
          </div>
          <PathViewer graph={graph} height={460} />
          <div className="two">
            <div>
              <h3>Valuation change by portfolio</h3>
              <Table rows={b.byPortfolio} rowKey={(r) => r.portfolioId}
                cols={[{ key: 'portfolioId', label: 'Portfolio' }, { key: 'units', label: 'Units', num: true, render: (r) => r.units.toLocaleString() },
                       { key: 'deltaMinor', label: 'Overstated by', num: true, render: (r) => money(r.deltaMinor, b.currency) }]} />
              <h3>By client account</h3>
              <Table rows={b.byClientAccount} rowKey={(r) => r.clientAccountId}
                cols={[{ key: 'clientAccountId', label: 'Client account' }, { key: 'portfolioId', label: 'Via' },
                       { key: 'shareBps', label: 'Share', num: true, render: (r) => pct(r.shareBps) },
                       { key: 'deltaMinor', label: 'Overstated by', num: true, render: (r) => money(r.deltaMinor, b.currency) }]} />
            </div>
            <div>
              <h3>Who must hear about it (OpenFGA-confirmed)</h3>
              <Table rows={advisers} rowKey={(r) => r.principalId}
                cols={[{ key: 'principalId', label: 'Person' }, { key: 'portfolios', label: 'Portfolios', render: (r) => r.portfolios.join(', ') },
                       { key: 'kind', label: 'Action', render: (r) => (r.kind === 'notify' ? <span className="ok">notify</span> : <span className="warn">{r.reason}</span>) },
                       { key: 'paths', label: 'Access path', render: (r) => r.paths.map((p: J) => `${p.relation}${p.viaTeam ? ` via ${p.viaTeam}` : ''}${p.delegatedBy ? ` delegated by ${p.delegatedBy}` : ''}`).join('; ') }]} />
              <h3>Owners to sign off</h3>
              <Table rows={Object.entries(b.owners).map(([k, v]) => ({ k, v }))} rowKey={(r) => r.k}
                cols={[{ key: 'k', label: 'Dataset or report' }, { key: 'v', label: 'Owning team' }]} />
            </div>
          </div>
          <p className="note">{b.calculation.method} ({b.calculation.where}). OpenFGA checks: {b.checks.length}, model {b.checks[0]?.modelId}.</p>
        </>
      )}
    </Frame>
  )
}
