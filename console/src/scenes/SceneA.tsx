import { useMemo, useState } from 'react'
import type { J, Result } from '../api'
import { BaselineBody, Frame, PathViewer, Stat, Table } from '../components'
import { money, when } from '../format'
import { paymentNetwork } from '../graph'
import { useApp, useBaseline, useView, useViews } from '../state'

export function SceneA() {
  const { backend } = useApp()
  const views = useViews('A')
  const network = useView(views.find((v) => v.id === 'a.network'))
  const base = useBaseline('A')
  const [replays, setReplays] = useState<Result[]>([])
  const [busy, setBusy] = useState(false)
  const b = network.result?.body
  const graph = useMemo(() => (b ? paymentNetwork(b) : null), [b])

  async function replay() {
    setBusy(true)
    try {
      const v = views.find((x) => x.id === 'a.replay')!
      const r = await backend.view(v)
      setReplays((p) => [...p, r])
    } finally {
      setBusy(false)
    }
  }

  return (
    <Frame scene="A" persona="fraud_analyst" loaded={network}
      tools={<button onClick={replay} disabled={busy}>{busy ? 'Replaying…' : 'Replay the payment stream'}</button>}
      baseline={
        <BaselineBody loaded={base}>
          {(x: J) => (
            <>
              <p className="method">{x.baseline?.method}</p>
              <Stat label="Prior confirmed cases on the payer" value={x.baseline?.directPriorCases?.length ?? 0} />
              <Stat label="Held for review" value={x.baseline?.flagged ? 'Yes' : 'No'} tone={x.baseline?.flagged ? 'bad' : 'ok'}
                note="The payer has no case of its own, so the direct lookup passes the payment." />
            </>
          )}
        </BaselineBody>
      }>
      {b && graph && (
        <>
          <div className="stats">
            <Stat label="Payment" value={`${b.payment.paymentId}: ${b.payment.payerId} → ${b.payment.payeeId}`} note={`${money(b.payment.amountMinor, b.payment.currency)} · ${b.payment.status}`} />
            <Stat label="Decision time" value={when(b.asOf)} />
            <Stat label="Held for review" value={b.graph.flagged ? 'Yes' : 'No'} tone={b.graph.flagged ? 'bad' : 'ok'}
              note={`${b.graph.paths.length} evidence path${b.graph.paths.length === 1 ? '' : 's'} within ${b.limits.hops} hops`} />
            <Stat label="Alert candidates" value={b.alerts.length} note={b.alerts.map((a: J) => `${a.alertId} (${a.status})`).join(', ')} />
          </div>
          <p className="method">{b.graph.method}. Devices with more than {b.limits.maxDeviceDegree} accounts are excluded before expansion.</p>
          <PathViewer graph={graph} direction="down" />
          <h3>Evidence paths</h3>
          <Table rows={b.graph.paths} rowKey={(p) => `${p.device}${p.linkedAccount}${p.case}`}
            cols={[{ key: 'account', label: 'Payer' }, { key: 'device', label: 'Shared device' },
                   { key: 'deviceSeenAt', label: 'Payer used it', render: (p) => when(p.deviceSeenAt) },
                   { key: 'linkedAccount', label: 'Linked account' }, { key: 'case', label: 'Confirmed case' },
                   { key: 'caseKnownAt', label: 'Case known', render: (p) => when(p.caseKnownAt) }]} />
          <h3>Excluded by the as-of cut</h3>
          <Table rows={b.exclusions.futureCases} rowKey={(c) => c.caseId} empty="Nothing excluded"
            cols={[{ key: 'caseId', label: 'Case' }, { key: 'via', label: 'Reached' }, { key: 'knownAt', label: 'Known', render: (c) => when(c.knownAt) }]} />
          {replays.length > 0 && (
            <>
              <h3>Replays</h3>
              <Table rows={replays.map((r, i): J => ({ n: i + 1, ...r.body }))} rowKey={(r) => String(r.n)}
                cols={[{ key: 'n', label: '#', num: true }, { key: 'events', label: 'Events', num: true },
                       { key: 'accepted', label: 'Accepted', num: true }, { key: 'duplicate', label: 'Duplicate', num: true },
                       { key: 'alerts', label: 'Alerts', render: (r) => `${r.alerts?.alreadyOpen ?? 0} already open, ${r.alerts?.opened ?? 0} opened` }]} />
              <p className="note">Replaying the same events changes nothing: one payment, one alert candidate.</p>
            </>
          )}
        </>
      )}
    </Frame>
  )
}
