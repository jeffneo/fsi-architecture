import type { J } from '../api'
import { Frame, Stat, Table } from '../components'
import { money, ratio, when } from '../format'
import { useApp, useView, useViews } from '../state'

const METRICS = ['precision', 'recall', 'lossCaptured', 'brier'] as const

function ci(m: J, k: string) {
  const c = m.ci95?.[k]
  return c ? `${ratio(m[k])} [${ratio(c[0])}, ${ratio(c[1])}]` : ratio(m[k])
}

export function SceneD() {
  const { showBaseline } = useApp()
  const views = useViews('D')
  const loaded = useView(views[0])
  const b = loaded.result?.body
  // The baseline model is part of the recorded comparison itself: same splits, same budget, same tuning.
  const rows: J[] = b?.models
    ? Object.entries(b.models as J)
        .filter(([id]) => showBaseline || id !== 'xgb-baseline')
        .map(([id, m]) => ({ id, ...(m as J) }))
    : []
  const p7 = b?.explanation
  return (
    <Frame scene="D" persona="fraud_analyst" loaded={loaded}>
      {b && (
        <>
          <div className="stats">
            <Stat label="Review budget" value={`${b.reviewBudget.reviewSlots} reviews`} note={b.reviewBudget.rule} />
            <Stat label="Held-out test" value={`${b.test.payments.toLocaleString()} payments`}
              note={`${b.test.confirmed} confirmed (${money(b.test.confirmedValueMinor)}), ${when(b.splits.test.from)} to ${when(b.splits.test.to)}`} />
            <Stat label="Model run" value={b.modelRunId} note={`data run ${b.dataRun}`} />
          </div>
          <h3>Cohort metrics at the same budget (95% interval, paired day-level bootstrap)</h3>
          <Table rows={rows} rowKey={(r) => r.id}
            cols={[{ key: 'id', label: 'Model', render: (r) => (r.id === 'xgb-baseline' ? <strong>{r.id} (baseline columns)</strong> : r.id) },
                   ...METRICS.map((k) => ({ key: k, label: k, num: true, render: (r: J) => ci(r, k) })),
                   { key: 'unseen', label: 'Unseen networks reviewed', num: true,
                     render: (r: J) => `${r.unseenNetworks.confirmedReviewed} of ${r.unseenNetworks.confirmed}` }]} />
          {showBaseline && (
            <>
              <h3>Difference against the baseline model</h3>
              <Table rows={Object.entries(b.lift as J).map(([k, v]) => ({ k, ...(v as J) }))} rowKey={(r) => r.k}
                cols={[{ key: 'k', label: 'Comparison' },
                       ...['precision', 'recall', 'lossCaptured'].map((m) => ({
                         key: m, label: m, num: true,
                         render: (r: J) => {
                           const x = r[m]
                           const sig = x.ci95[0] > 0 || x.ci95[1] < 0
                           return <span className={sig ? (x.difference > 0 ? 'ok' : 'bad') : ''}>{`${x.difference > 0 ? '+' : ''}${ratio(x.difference)} [${ratio(x.ci95[0])}, ${ratio(x.ci95[1])}]`}</span>
                         },
                       }))]} />
            </>
          )}
          {p7 && (
            <>
              <h3>Why P7 scored as it did (decision at {when(p7.decisionAt)})</h3>
              <Table rows={Object.entries(p7.models as J).filter(([id]) => showBaseline || id !== 'xgb-baseline').map(([id, m]): J => ({ id, ...(m as J) }))}
                rowKey={(r) => r.id}
                cols={[{ key: 'id', label: 'Model' }, { key: 'score', label: 'Score', num: true, render: (r) => ratio(r.score) },
                       { key: 'contributions', label: `Largest contributions (${'log-odds'})`,
                         render: (r) => Object.entries(r.contributions ?? {}).sort((a, c) => Math.abs(c[1] as number) - Math.abs(a[1] as number))
                           .slice(0, 4).map(([f, v]) => `${f} ${(v as number) > 0 ? '+' : ''}${ratio(v as number, 2)}`).join(' · ') }]} />
            </>
          )}
          <ul className="notes">{b.notes.map((n: string) => <li key={n}>{n}</li>)}</ul>
        </>
      )}
      {loaded.result?.status === 404 && <div className="banner">No model comparison recorded: run make history &amp;&amp; make models.</div>}
    </Frame>
  )
}
