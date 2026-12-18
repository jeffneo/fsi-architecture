import { useMemo, useState } from 'react'
import type { J, ViewDef } from '../api'
import { AsOfClock, BaselineBody, Frame, PathViewer, Stat, Table } from '../components'
import { money, party, pct, when } from '../format'
import { exposure } from '../graph'
import { useBaseline, useView, useViews } from '../state'

const bpsCell = (limit: number) => (r: J) => <span className={r.bps > limit ? 'bad' : ''}>{pct(r.bps)}</span>

export function SceneC() {
  const views = useViews('C')
  const [view, setView] = useState<ViewDef | undefined>(undefined)
  const current = view ?? views[0]
  const loaded = useView(current)
  const base = useBaseline('C', current?.asOf)
  const [group, setGroup] = useState<string | null>(null)
  const b = loaded.result?.body
  const graph = useMemo(() => (b ? exposure(b, group) : null), [b, group])
  const positions: J[] = (b?.positions ?? []).filter((p: J) => !group || p.groupId === group || p.disputedGroupId === group)
  return (
    <Frame scene="C" persona="portfolio_risk" loaded={loaded}
      tools={<AsOfClock views={views} current={current} onPick={(v) => { setView(v); setGroup(null) }} />}
      baseline={
        <BaselineBody loaded={base}>
          {(x: J) =>
            Object.entries(x.baseline ?? {}).map(([method, rows]) => (
              <div key={method}>
                <h3>{method}</h3>
                <Table rows={rows as J[]} rowKey={(r) => r.issuerId ?? r.groupId}
                  cols={[{ key: 'id', label: 'Issuer or group', render: (r) => party(r.issuerId ?? r.groupId) },
                         { key: 'valueMinor', label: 'Value', num: true, render: (r) => money(r.valueMinor) },
                         { key: 'bps', label: 'Share', num: true, render: bpsCell(4000) }]} />
              </div>
            ))
          }
        </BaselineBody>
      }>
      {b && graph && (
        <>
          <div className="stats">
            <Stat label="Portfolio" value={b.portfolioId} note={`snapshot ${b.snapshot.snapshotId}, published ${when(b.snapshot.publishedAt)}`} />
            <Stat label="Total" value={money(b.totalMinor, b.currency)} />
            <Stat label="Limit" value={pct(b.limitBps)} note="per ultimate group" />
            <Stat label="Over the limit" value={b.breaches.length ? b.breaches.map(party).join(', ') : 'None'} tone={b.breaches.length ? 'bad' : 'ok'} />
            <Stat label="Definition of control" value={b.definition.definitionId} note={b.definition.status} />
          </div>
          {b.snapshot.stale && <div className="banner stale">Snapshot {b.snapshot.snapshotId} is not the latest ({b.snapshot.latestSnapshotId}).</div>}
          <div className="two">
            <div>
              <h3>Direct issuer view</h3>
              <Table rows={b.direct} rowKey={(r) => r.issuerId}
                cols={[{ key: 'issuerId', label: 'Issuer', render: (r) => party(r.issuerId) },
                       { key: 'valueMinor', label: 'Value', num: true, render: (r) => money(r.valueMinor) },
                       { key: 'bps', label: 'Share', num: true, render: bpsCell(b.limitBps) }]} />
            </div>
            <div>
              <h3>Ultimate group view (select one)</h3>
              <Table rows={b.groups} rowKey={(r) => r.groupId} selected={group} onSelect={setGroup}
                cols={[{ key: 'groupId', label: 'Group', render: (r) => party(r.groupId) },
                       { key: 'members', label: 'Members', render: (r) => r.members.join(', ') },
                       { key: 'valueMinor', label: 'Value', num: true, render: (r) => money(r.valueMinor) },
                       { key: 'bps', label: 'Share', num: true, render: bpsCell(b.limitBps) }]} />
              {b.disputed.length > 0 && (
                <>
                  <h3>Disputed control (not assigned to a group)</h3>
                  <Table rows={b.disputed} rowKey={(r) => r.groupId}
                    cols={[{ key: 'groupId', label: 'Would-be group', render: (r) => party(r.groupId) },
                           { key: 'valueMinor', label: 'Value', num: true, render: (r) => money(r.valueMinor) },
                           { key: 'bps', label: 'Share', num: true, render: (r) => pct(r.bps) }]} />
                </>
              )}
            </div>
          </div>
          <PathViewer graph={graph} height={300} />
          <h3>Positions{group ? ` in ${party(group)}` : ''}</h3>
          <Table rows={positions} rowKey={(p) => p.positionId}
            cols={[{ key: 'positionId', label: 'Position' }, { key: 'issuerId', label: 'Issuer', render: (p) => party(p.issuerId) },
                   { key: 'valueMinor', label: 'Value', num: true, render: (p) => money(p.valueMinor, p.currency) },
                   { key: 'status', label: 'Status' },
                   { key: 'groupId', label: 'Group', render: (p) => p.groupId ?? (p.disputedGroupId ? `${p.disputedGroupId} (disputed)` : '–') },
                   { key: 'groupPaths', label: 'Control path', render: (p) => (p.groupPaths ?? []).map((c: string[]) => c.join(' → ')).join('; ') || '–' }]} />
          <p className="note">
            Reconciliation: {b.reconciliation.positions} positions, {money(b.reconciliation.positionsMinor)} held,{' '}
            {money(b.reconciliation.assignedMinor)} assigned, {money(b.reconciliation.unknownMinor)} unknown ·{' '}
            {b.reconciliation.balanced ? 'balanced' : 'NOT balanced'}. Group exposure assigns the full value of controlled issuers.
          </p>
        </>
      )}
    </Frame>
  )
}
