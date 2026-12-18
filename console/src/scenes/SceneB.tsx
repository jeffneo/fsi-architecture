import { useMemo, useState } from 'react'
import type { J, ViewDef } from '../api'
import { AsOfClock, BaselineBody, Frame, PathViewer, Stat, Table } from '../components'
import { controllers, party, pct } from '../format'
import { ownership } from '../graph'
import { useApp, useBaseline, useView, useViews } from '../state'
import { ControlButton } from './controls'

export function SceneB() {
  const { status } = useApp()
  const views = useViews('B')
  const [view, setView] = useState<ViewDef | undefined>(undefined)
  const current = view ?? views[0]
  const loaded = useView(current)
  const base = useBaseline('B', current?.asOf)
  const b = loaded.result?.body
  const graph = useMemo(() => (b ? ownership(b.paths ?? []) : null), [b])
  return (
    <Frame scene="B" persona="credit_analyst" loaded={loaded}
      tools={
        <>
          <AsOfClock views={views} current={current} onPick={setView} />
          {status?.state === 'original' && <ControlButton op="correct" label="Apply the corrected ownership sample" />}
          {status?.correctionApplied && <span className="chip warn">Correction applied (BR-CO v2)</span>}
        </>
      }
      baseline={
        <BaselineBody loaded={base}>
          {(x: J) => (
            <>
              <p className="method">{x.baseline?.method}</p>
              {x.baseline?.rows?.unavailable ? (
                <div className="banner error">{x.baseline.rows.unavailable}</div>
              ) : (
                <Table rows={x.baseline?.rows ?? []} rowKey={(r) => r.chain.join('>')}
                  cols={[{ key: 'chain', label: 'Chain', render: (r) => r.chain.join(' → ') },
                         { key: 'cumulativeStakeBps', label: 'Cumulative stake', num: true, render: (r) => pct(r.cumulativeStakeBps) },
                         { key: 'verifiedPrefix', label: 'Verified as far as', render: (r) => r.verifiedPrefix.join(' → ') || '–' }]} />
              )}
              <p className="note">Same as-of rules and hop limit as the graph traversal (adapters/T07_postgresql/baseline.sql).
                Where the two answers agree, this question alone does not need the graph.</p>
            </>
          )}
        </BaselineBody>
      }>
      {b && graph && (
        <>
          <div className="stats">
            <Stat label="Controlled by" value={controllers(b).map(party).join(', ') || 'Nobody'}
              tone={controllers(b).length ? undefined : 'warn'} note={`under ${b.definition.definitionId} (${b.definition.status})`} />
            <Stat label="Verified control paths" value={b.verifiedControlPaths.length} note={b.verifiedControlPaths.map((p: string[]) => p.join(' → ')).join('; ')} />
            <Stat label="Indirect interest" value={b.indirectInterest.map((i: J) => `${i.path[0]} ${pct(i.stakeBps)}`).join(', ') || '–'} />
            <Stat label="Disputed or unverified links" value={b.disputedLinks.length + b.unverifiedLinks.length}
              tone={b.disputedLinks.length + b.unverifiedLinks.length ? 'warn' : undefined} />
          </div>
          <PathViewer graph={graph} height={260} />
          <h3>Ownership paths into {party(b.partyId)}</h3>
          <Table rows={b.paths} rowKey={(p) => p.chain.join('>')}
            cols={[{ key: 'chain', label: 'Chain', render: (p) => p.chain.join(' → ') },
                   { key: 'cumulativeStakeBps', label: 'Cumulative stake', num: true, render: (p) => pct(p.cumulativeStakeBps) },
                   { key: 'verifiedPrefix', label: 'Verified as far as', render: (p) => p.verifiedPrefix.join(' → ') || '–' },
                   { key: 'hops', label: 'Filings', render: (p) => p.hops.map((h: J) => `${h.assertionId} ${h.docId ?? '?'} v${h.version}`).join(', ') }]} />
          {(b.disputedLinks.length > 0 || b.unverifiedLinks.length > 0) && (
            <>
              <h3>Links that need review</h3>
              <pre className="json small">{JSON.stringify({ disputed: b.disputedLinks, unverified: b.unverifiedLinks }, null, 1)}</pre>
            </>
          )}
        </>
      )}
    </Frame>
  )
}
