// The seven architectures as stories. Each story asks the gateway the same questions as the v1 screen (same views,
// same personas, same incumbent comparison) and turns the answer into chapters. Every figure and name in a chapter
// comes from a response; when a response lacks something, the chapter says so instead of filling it in.

import { useMemo, useState, type ReactNode } from 'react'
import type { J, Result, ViewDef } from '../api'
import { Table } from '../components'
import { NAMES, PERSONAS, controllers, day, money, party, pct, ratio, when } from '../format'
import { evidencePaths, exposure, incident, ownership, paymentNetwork } from '../graph'
import { ControlButton } from '../scenes/controls'
import { useApp, useBaseline, useView, useViews, type Loaded } from '../state'
import { Facts, Figure, Story, type Chapter } from './Story'

const name = (id: string) => NAMES[id] ?? id
const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`
const list = (xs: string[]) => (xs.length <= 1 ? xs.join('') : `${xs.slice(0, -1).join(', ')} and ${xs[xs.length - 1]}`)
const ok = (l: Loaded): J | undefined => (l.result && l.result.status < 400 ? l.result.body : undefined)
const baseBody = (l: Loaded): J | undefined => (l.result && l.result.status < 400 ? l.result.body : undefined)

function waiting(l: Loaded, what = 'the incumbent method'): ReactNode {
  if (l.error) return `Could not run ${what}: ${l.error}`
  if (l.result && l.result.status >= 400) return `${what} is not available: ${l.result.body.message ?? l.result.body.error}`
  return `Running ${what}…`
}

function useAsOf(scene: string) {
  const views = useViews(scene)
  const [pick, setPick] = useState<ViewDef | undefined>(undefined)
  const current = pick ?? views[0]
  return { views, current, onPick: setPick }
}

// ---------------------------------------------------------------- A
export function StoryA() {
  const { backend } = useApp()
  const views = useViews('A')
  const net = useView(views.find((v) => v.id === 'a.network'))
  const base = useBaseline('A')
  const [replays, setReplays] = useState<Result[]>([])
  const [busy, setBusy] = useState(false)
  const b = ok(net)
  const graph = useMemo(() => (b ? paymentNetwork(b) : null), [b])

  async function replay() {
    setBusy(true)
    try {
      setReplays([...replays, await backend.view(views.find((x) => x.id === 'a.replay')!)])
    } finally {
      setBusy(false)
    }
  }

  const chapters: Chapter[] = []
  if (b) {
    const p = b.payment
    const payer = `acct:${p.payerId}`
    const payee = `acct:${p.payeeId}`
    const paths: J[] = b.graph.paths
    const pathIds = paths.flatMap((x) => [`acct:${x.account}`, `dev:${x.device}`, `acct:${x.linkedAccount}`, `case:${x.case}`])
    const future: J[] = b.exclusions?.futureCases ?? []
    const hubs: J[] = b.exclusions?.hubDevices ?? []
    const x = baseBody(base)
    chapters.push({
      id: 'payment', title: 'The payment', focus: [payer, payee],
      lead: <>{p.paymentId} moves {money(p.amountMinor, p.currency)} from {p.payerId} to {p.payeeId} at {when(b.asOf)}.</>,
      body: <><p>The decision has to be made before it settles, with only what was known at that moment.</p>
        <Facts rows={[['Status', p.status], ['Version', p.version], ['Events', (p.history ?? []).map((h: J) => h.eventId).join(', ') || '–']]} /></>,
    })
    chapters.push({
      id: 'incumbent', title: 'The incumbent check', focus: [payer],
      lead: x ? <>The {x.baseline.method} asks one thing: does {p.payerId} have a confirmed case of its own? It has {x.baseline.directPriorCases.length ? plural(x.baseline.directPriorCases.length, 'case') : 'none'}, so {p.paymentId} {x.baseline.flagged ? 'is held' : 'would pass'}.</> : waiting(base),
      body: <p>The lookup sees the payer and nothing around it.</p>,
    })
    chapters.push({
      id: 'hops', title: `${b.limits.hops} hops out`, focus: [payer, ...pathIds],
      lead: paths.length
        ? <>{paths.map((q, k) => <span key={k}>{q.account} used device {q.device} at {when(q.deviceSeenAt)}. {q.linkedAccount} used the same device on {day(q.linkedSeenAt)}, and {q.linkedAccount} has confirmed case {q.case}, known since {day(q.caseKnownAt)}. </span>)}</>
        : <>No path within {b.limits.hops} hops reaches a confirmed case.</>,
      body: <p>{b.graph.method}. Devices shared by more than {b.limits.maxDeviceDegree} accounts are excluded before expansion{hubs.length ? ` (${plural(hubs.length, 'device')} excluded here)` : ''}.</p>,
    })
    chapters.push({
      id: 'cut', title: 'The as-of cut', focus: [payer, ...future.map((f) => `case:${f.caseId}`)],
      lead: future.length
        ? <>{future.map((f) => <span key={f.caseId}>Case {f.caseId} ({f.via === 'direct' ? `on ${p.payerId} itself` : `via ${f.via}`}) is real, but it was only known from {day(f.knownAt)}. </span>)}It is drawn dimmed and left out of the decision.</>
        : <>Nothing reached here was known only after the decision.</>,
      body: <p>Every fact carries the time it became known; the traversal reads only what was known at {when(b.asOf)}.</p>,
    })
    chapters.push({
      id: 'decision', title: 'The decision', focus: [payer, payee, ...pathIds], tone: b.graph.flagged ? 'bad' : 'ok',
      lead: <>{b.graph.flagged ? `Hold ${p.paymentId} for review` : `${p.paymentId} passes`}: {plural(paths.length, 'evidence path')}, {plural(b.alerts.length, 'alert candidate')}{b.alerts.length ? ` (${b.alerts.map((a: J) => `${a.alertId}, ${a.status}`).join('; ')})` : ''}.</>,
      body: <>
        <p>A network link is a reason to look, never proof of fraud.</p>
        {replays.length > 0 && (
          <ul className="replays">
            {replays.map((r, k) => (
              <li key={k}>Replay {k + 1}: {r.body.events} events, {r.body.accepted} accepted, {r.body.duplicate} duplicate · alerts {r.body.alerts?.opened ?? 0} opened, {r.body.alerts?.alreadyOpen ?? 0} already open</li>
            ))}
          </ul>
        )}
        {replays.length > 0 && <p className="muted">Replaying the same events changes nothing: one payment, one alert candidate.</p>}
      </>,
      actions: <button className="primary" onClick={replay} disabled={busy}>{busy ? 'Replaying…' : 'Replay the payment stream'}</button>,
    })
  }
  const details = b && (
    <>
      <h3>Evidence paths</h3>
      <Table rows={b.graph.paths} rowKey={(p) => `${p.device}${p.linkedAccount}${p.case}`}
        cols={[{ key: 'account', label: 'Payer' }, { key: 'device', label: 'Shared device' },
               { key: 'deviceSeenAt', label: 'Payer used it', render: (p) => when(p.deviceSeenAt) },
               { key: 'linkedAccount', label: 'Linked account' }, { key: 'case', label: 'Confirmed case' },
               { key: 'caseKnownAt', label: 'Case known', render: (p) => when(p.caseKnownAt) }]} />
      <h3>Excluded by the as-of cut</h3>
      <Table rows={b.exclusions.futureCases} rowKey={(c) => c.caseId} empty="Nothing excluded"
        cols={[{ key: 'caseId', label: 'Case' }, { key: 'via', label: 'Reached' }, { key: 'knownAt', label: 'Known', render: (c) => when(c.knownAt) }]} />
    </>
  )
  return <Story scene="A" persona="fraud_analyst" loaded={net} chapters={chapters} graph={graph} details={details} />
}

// ---------------------------------------------------------------- B
export function StoryB() {
  const { status } = useApp()
  const asOf = useAsOf('B')
  const loaded = useView(asOf.current)
  const base = useBaseline('B', asOf.current?.asOf)
  const b = ok(loaded)
  const graph = useMemo(() => (b ? ownership(b.paths ?? []) : null), [b])
  const chapters: Chapter[] = []
  if (b) {
    const target = `party:${b.partyId}`
    const cs = controllers(b)
    const hops = new Map<string, J>()
    for (const p of b.paths as J[]) for (const h of p.hops) hops.set(h.assertionId, h)
    const controlNodes = [...new Set((b.verifiedControlPaths as string[][]).flat().map((id) => `party:${id}`))]
    const review: J[] = [...b.disputedLinks, ...b.unverifiedLinks]
    const corrected = [...hops.values()].filter((h) => h.version > 1)
    const x = baseBody(base)
    chapters.push({
      id: 'question', title: 'The question', focus: [target],
      lead: <>Who ultimately controls {party(b.partyId)} on {day(b.asOf)}?</>,
      body: <p>Under {b.definition.definitionId} ({b.definition.status}): {b.definition.summary}.</p>,
    })
    chapters.push({
      id: 'ownership', title: 'Ownership', focus: null,
      lead: <>{plural(b.paths.length, 'ownership path')} reach {name(b.partyId)}: {list([...hops.values()].map((h) => {
        const [o, d] = String(h.assertionId).split('-')
        return `${name(o)} owns ${pct(h.stakeBps)} of ${name(d)} (${h.docId ?? 'no filing'} v${h.version})`
      }))}.</>,
      body: <p>Every stake comes from a filing, with the version that was current on {day(b.asOf)}.</p>,
    })
    chapters.push({
      id: 'control', title: 'Control', focus: cs.length ? controlNodes : [target], tone: cs.length ? undefined : 'warn',
      lead: cs.length
        ? <>{list(cs.map(name))} control{cs.length === 1 ? 's' : ''} {name(b.partyId)} through {(b.verifiedControlPaths as string[][]).map((p) => p.join(' → ')).join('; ')}, verified on every hop.</>
        : <>Nobody controls {name(b.partyId)} under {b.definition.definitionId}.</>,
      body: b.indirectInterest.length > 0 && <p>Indirect interest: {(b.indirectInterest as J[]).map((i) => `${name(i.path[0])} ${pct(i.stakeBps)} through ${i.path.join(' → ')}`).join('; ')}. A stake is not control: only a verified-control assertion is.</p>,
    })
    chapters.push({
      id: 'review', title: 'Links to review', focus: review.length ? null : controlNodes, tone: review.length ? 'warn' : 'ok',
      lead: review.length
        ? <>{plural(review.length, 'link needs', 'links need')} review: {review.map((l) => l.assertionId ?? l.hopId ?? JSON.stringify(l)).join(', ')}.</>
        : <>Every link on these paths is backed by a verified filing.</>,
      body: review.length > 0 && <pre className="json small">{JSON.stringify({ disputed: b.disputedLinks, unverified: b.unverifiedLinks }, null, 1)}</pre>,
    })
    chapters.push({
      id: 'filing', title: 'A new filing', focus: corrected.length ? corrected.flatMap((h) => String(h.assertionId).split('-').map((id) => `party:${id}`)) : null,
      lead: corrected.length
        ? <>The corrected filing is in: {corrected.map((h) => `${h.assertionId} is now version ${h.version} (${h.docId}), ${pct(h.stakeBps)}${h.verifiedControl ? ', verified' : ', unverified'}`).join('; ')}.</>
        : status?.correctionWritten
          ? <>A corrected filing has been written. Switch the as-of date to see when it takes effect.</>
          : <>A corrected ownership filing is waiting to be applied.</>,
      body: <p>Switch between June 1 and June 3 to see which answers the filing changes and which customers it affects.</p>,
      actions: !status?.correctionWritten && <ControlButton op="correct" label="Apply the corrected ownership sample" />,
    })
    chapters.push({
      id: 'incumbent', title: 'The incumbent check', focus: null,
      lead: x
        ? x.baseline?.rows?.unavailable
          ? <>{x.baseline.rows.unavailable}</>
          : <>{x.baseline.method} returns {plural(x.baseline.rows.length, 'chain')}, verified as far as {(x.baseline.rows as J[]).map((r) => r.verifiedPrefix.join(' → ') || '–').join('; ')}.</>
        : waiting(base),
      body: <p>Same as-of rules and hop limit as the graph traversal. Where the two answers agree, this question alone does not need the graph; the graph earns its place when the paths feed C, E and G.</p>,
    })
  }
  const details = b && (
    <>
      <h3>Ownership paths into {party(b.partyId)}</h3>
      <Table rows={b.paths} rowKey={(p) => p.chain.join('>')}
        cols={[{ key: 'chain', label: 'Chain', render: (p) => p.chain.join(' → ') },
               { key: 'cumulativeStakeBps', label: 'Cumulative stake', num: true, render: (p) => pct(p.cumulativeStakeBps) },
               { key: 'verifiedPrefix', label: 'Verified as far as', render: (p) => p.verifiedPrefix.join(' → ') || '–' },
               { key: 'hops', label: 'Filings', render: (p) => p.hops.map((h: J) => `${h.assertionId} ${h.docId ?? '?'} v${h.version}`).join(', ') }]} />
    </>
  )
  return (
    <Story scene="B" persona="credit_analyst" loaded={loaded} chapters={chapters} graph={graph} details={details}
      asOf={asOf} chips={status?.correctionApplied ? <span className="chip warn">Correction applied</span> : null} />
  )
}

// ---------------------------------------------------------------- C
export function StoryC() {
  const asOf = useAsOf('C')
  const loaded = useView(asOf.current)
  const base = useBaseline('C', asOf.current?.asOf)
  const b = ok(loaded)
  const graph = useMemo(() => (b ? exposure(b, null) : null), [b])
  const chapters: Chapter[] = []
  if (b) {
    const pf = `pf:${b.portfolioId}`
    const positions: J[] = b.positions
    const posIds = positions.map((p) => `pos:${p.positionId}`)
    const directBreach = (b.direct as J[]).filter((d) => d.breached)
    const rolled = (b.groups as J[]).filter((g) => g.members.length > 1)
    const nodesOf = (groupIds: string[]) => {
      const ps = positions.filter((p) => groupIds.includes(p.groupId) || groupIds.includes(p.disputedGroupId))
      return [pf, ...ps.map((p) => `pos:${p.positionId}`), ...ps.flatMap((p) => (p.groupPaths ?? []).flat().map((id: string) => `party:${id}`)),
        ...ps.map((p) => `party:${p.issuerId}`), ...groupIds.map((g) => `party:${g}`)]
    }
    const x = baseBody(base)
    chapters.push({
      id: 'portfolio', title: 'The portfolio', focus: [pf, ...posIds],
      lead: <>{b.portfolioId} holds {money(b.totalMinor, b.currency)} across {plural(positions.length, 'position')}. The limit is {pct(b.limitBps)} per ultimate group.</>,
      body: <Facts rows={[['Snapshot', `${b.snapshot.snapshotId}, published ${day(b.snapshot.publishedAt)}${b.snapshot.stale ? ` (not the latest: ${b.snapshot.latestSnapshotId})` : ''}`], ['Definition of control', `${b.definition.definitionId} (${b.definition.status})`]]} />,
    })
    chapters.push({
      id: 'direct', title: 'Issuer by issuer', focus: [pf, ...posIds, ...(b.direct as J[]).map((d) => `party:${d.issuerId}`)],
      lead: <>Counted by issuer alone: {(b.direct as J[]).map((d) => `${name(d.issuerId)} ${pct(d.bps)}`).join(', ')}. {directBreach.length ? `Only ${list(directBreach.map((d) => name(d.issuerId)))} ${directBreach.length === 1 ? 'is' : 'are'} over the limit.` : 'Nothing is over the limit.'}</>,
      body: <p>This is the view a limit system gets when it does not look through ownership.</p>,
    })
    chapters.push({
      id: 'group', title: 'Look through to the group', focus: rolled.length ? nodesOf(rolled.map((g) => g.groupId)) : null,
      lead: rolled.length
        ? <>{rolled.map((g) => <span key={g.groupId}>Following verified control, {list(g.members.filter((m: string) => m !== g.groupId).map(name))} roll{g.members.length === 2 ? 's' : ''} up to {name(g.groupId)}: the group holds {pct(g.bps)} ({money(g.valueMinor, b.currency)}). </span>)}</>
        : <>No issuer here belongs to a larger group under {b.definition.definitionId}.</>,
      body: <p>Group exposure assigns the full value of every position whose issuer the group controls.</p>,
    })
    chapters.push({
      id: 'breaches', title: 'Over the limit', focus: b.breaches.length ? nodesOf(b.breaches) : null, tone: b.breaches.length ? 'bad' : 'ok',
      lead: b.breaches.length
        ? <>Over the {pct(b.limitBps)} limit: {list((b.groups as J[]).filter((g) => g.breached).map((g) => `${name(g.groupId)} at ${pct(g.bps)}`))}.</>
        : <>No group is over the {pct(b.limitBps)} limit.</>,
      body: <p>{b.disputed.length ? `${plural(b.disputed.length, 'group')} with disputed control ${(b.disputed as J[]).map((d) => `${name(d.groupId)} ${pct(d.bps)}`).join(', ')} not assigned. ` : ''}{b.unknown.valueMinor ? `${money(b.unknown.valueMinor)} could not be assigned. ` : ''}Reconciliation: {b.reconciliation.positions} positions, {money(b.reconciliation.positionsMinor)} held, {money(b.reconciliation.assignedMinor)} assigned, {money(b.reconciliation.unknownMinor)} unknown, {b.reconciliation.balanced ? 'balanced' : 'NOT balanced'}.</p>,
    })
    chapters.push({
      id: 'incumbent', title: 'The incumbent methods', focus: [pf, ...posIds],
      lead: x
        ? <>{Object.entries(x.baseline as J).map(([method, rows]) => {
            const flagged = (rows as J[]).filter((r) => r.breached).map((r) => name(r.issuerId ?? r.groupId))
            return <span key={method}>The {method} flags {flagged.length ? list(flagged) : 'nothing'}. </span>
          })}The graph flags {list(b.breaches.map(name)) || 'nothing'}.</>
        : waiting(base, 'the incumbent methods'),
      body: <p>Same snapshot, same as-of time, same limit.</p>,
    })
  }
  const bps = (limit: number) => (r: J) => <span className={r.bps > limit ? 'bad' : ''}>{pct(r.bps)}</span>
  const details = b && (
    <>
      <div className="two">
        <div>
          <h3>Direct issuer view</h3>
          <Table rows={b.direct} rowKey={(r) => r.issuerId}
            cols={[{ key: 'issuerId', label: 'Issuer', render: (r) => party(r.issuerId) },
                   { key: 'valueMinor', label: 'Value', num: true, render: (r) => money(r.valueMinor) },
                   { key: 'bps', label: 'Share', num: true, render: bps(b.limitBps) }]} />
        </div>
        <div>
          <h3>Ultimate group view</h3>
          <Table rows={b.groups} rowKey={(r) => r.groupId}
            cols={[{ key: 'groupId', label: 'Group', render: (r) => party(r.groupId) },
                   { key: 'members', label: 'Members', render: (r) => r.members.join(', ') },
                   { key: 'valueMinor', label: 'Value', num: true, render: (r) => money(r.valueMinor) },
                   { key: 'bps', label: 'Share', num: true, render: bps(b.limitBps) }]} />
        </div>
      </div>
      <h3>Positions</h3>
      <Table rows={b.positions} rowKey={(p) => p.positionId}
        cols={[{ key: 'positionId', label: 'Position' }, { key: 'issuerId', label: 'Issuer', render: (p) => party(p.issuerId) },
               { key: 'valueMinor', label: 'Value', num: true, render: (p) => money(p.valueMinor, p.currency) },
               { key: 'status', label: 'Status' },
               { key: 'groupPaths', label: 'Control path', render: (p) => (p.groupPaths ?? []).map((c: string[]) => c.join(' → ')).join('; ') || '–' }]} />
    </>
  )
  return <Story scene="C" persona="portfolio_risk" loaded={loaded} chapters={chapters} graph={graph} details={details} asOf={asOf} />
}

// ---------------------------------------------------------------- D
const METRIC: Record<string, string> = {
  lossCaptured: 'share of confirmed loss reviewed',
  precision: 'share of reviews that were confirmed fraud',
  recall: 'share of confirmed fraud reviewed',
}

function Board({ models, metric }: { models: J; metric: keyof typeof METRIC }) {
  const rows = Object.entries(models).map(([id, m]) => ({ id, v: (m as J)[metric] as number, ci: (m as J).ci95?.[metric] as [number, number] | undefined }))
  const top = Math.max(...rows.map((r) => r.ci?.[1] ?? r.v), 0.01)
  const best = Math.max(...rows.map((r) => r.v))
  return (
    <div className="board glass">
      <div className="board-title">{METRIC[metric]} · 95% interval</div>
      {rows.map((r) => (
        <div key={r.id} className={`bar-row ${r.v === best ? 'best' : ''} ${r.id === 'xgb-baseline' ? 'base' : ''}`}>
          <span className="bar-name">{r.id}{r.id === 'xgb-baseline' ? ' · baseline columns' : ''}</span>
          <span className="bar-track">
            <i className="bar" style={{ width: `${(r.v / top) * 100}%` }} />
            {r.ci && <i className="ci" style={{ left: `${(r.ci[0] / top) * 100}%`, width: `${((r.ci[1] - r.ci[0]) / top) * 100}%` }} />}
          </span>
          <b>{ratio(r.v)}</b>
        </div>
      ))}
    </div>
  )
}

export function StoryD() {
  const views = useViews('D')
  const loaded = useView(views[0])
  const b = ok(loaded)
  const chapters: Chapter[] = []
  if (b) {
    const models = b.models as J
    const ranked = (k: string) => Object.entries(models).sort((a, c) => (c[1] as J)[k] - (a[1] as J)[k])
    const sig = Object.entries(b.lift as J).flatMap(([cmp, v]) =>
      ['precision', 'recall', 'lossCaptured'].filter((m) => (v as J)[m].ci95[0] > 0 || (v as J)[m].ci95[1] < 0)
        .map((m) => `${cmp}: ${m} ${(v as J)[m].difference > 0 ? '+' : ''}${ratio((v as J)[m].difference)} [${ratio((v as J)[m].ci95[0])}, ${ratio((v as J)[m].ci95[1])}]`))
    const p7 = b.explanation
    chapters.push({
      id: 'budget', title: 'The budget',
      lead: <>Each day the team can review {b.reviewBudget.reviewSlots} payments: {b.reviewBudget.rule}.</>,
      board: (
        <div className="figures glass">
          <Figure value={b.reviewBudget.reviewSlots} label="reviews a day" />
          <Figure value={b.test.payments.toLocaleString()} label={`held-out payments over ${b.test.days} days`} />
          <Figure value={b.test.confirmed} label={`confirmed cases, ${money(b.test.confirmedValueMinor)}`} />
          <Figure value={Object.keys(models).length} label="models, same splits and budget" />
        </div>
      ),
      body: <p>Test window {day(b.splits.test.from)} to {day(b.splits.test.to)}, labels as known by {day(b.splits.test.labelsKnownBy)}. Model run {b.modelRunId} on data run {b.dataRun}.</p>,
    })
    for (const m of ['lossCaptured', 'precision', 'recall'] as const) {
      const [id, v] = ranked(m)[0]
      chapters.push({
        id: m, title: m === 'lossCaptured' ? 'Loss captured' : m[0].toUpperCase() + m.slice(1),
        lead: <>At the same budget, {id} has the highest point estimate for the {METRIC[m]}: {ratio((v as J)[m])}.</>,
        board: <Board models={models} metric={m} />,
        body: <p>The bar is the point estimate; the band is its 95% interval from a paired day-level bootstrap. Overlapping bands are not a difference.</p>,
      })
    }
    chapters.push({
      id: 'lift', title: 'Against the baseline columns', tone: sig.length ? undefined : 'warn',
      lead: sig.length ? <>Differences outside their 95% interval: {sig.join('; ')}.</> : <>No difference against the baseline columns is outside its 95% interval.</>,
      board: <Board models={models} metric="lossCaptured" />,
      body: <p>Everything else is within noise at this sample size.</p>,
    })
    chapters.push({
      id: 'unseen', title: 'Networks never seen in training',
      lead: <>On {b.test.unseenNetworkPayments.toLocaleString()} payments from networks absent from training: {Object.entries(models).map(([id, m]) => `${id} reviewed ${(m as J).unseenNetworks.confirmedReviewed} of ${(m as J).unseenNetworks.confirmed}`).join('; ')}.</>,
      board: <Board models={models} metric="recall" />,
    })
    if (p7) {
      chapters.push({
        id: 'p7', title: `Why ${p7.paymentId} scored as it did`,
        lead: <>At {when(p7.decisionAt)}: {Object.entries(p7.models as J).map(([id, m]) => `${id} scored ${p7.paymentId} at ${ratio((m as J).score)}`).join(', ')}.</>,
        board: (
          <div className="figures glass contrib">
            {Object.entries(p7.models as J).map(([id, m]) => (
              <div key={id} className="contrib-col">
                <h4>{id}</h4>
                {Object.entries((m as J).contributions as J).sort((a, c) => Math.abs(c[1] as number) - Math.abs(a[1] as number)).slice(0, 6).map(([f, v]) => (
                  <div key={f} className="contrib-row"><span>{f}</span><i className={(v as number) > 0 ? 'up' : 'down'} style={{ width: `${Math.min(100, Math.abs(v as number) * 30)}%` }} /><b>{(v as number) > 0 ? '+' : ''}{ratio(v as number, 2)}</b></div>
                ))}
              </div>
            ))}
          </div>
        ),
        body: <p>Contributions in log-odds. {b.notes[0]}</p>,
      })
    }
  }
  const details = b && <ul className="notes">{(b.notes as string[]).map((n) => <li key={n}>{n}</li>)}</ul>
  const missing = loaded.result?.status === 404
  return (
    <Story scene="D" persona="fraud_analyst" loaded={missing ? { ...loaded, error: 'No model comparison recorded: run make history && make models.' } : loaded}
      chapters={chapters} details={details} />
  )
}

// ---------------------------------------------------------------- E
export function StoryE() {
  const { status } = useApp()
  const views = useViews('E')
  const graphView = views.find((v) => v.id === 'e.graph')
  const loaded = useView(graphView)
  const text = useView(views.find((v) => v.id === 'e.text'))
  const restricted = useView(views.find((v) => v.id === 'e.restricted'))
  const b = ok(loaded)
  const graph = useMemo(() => evidencePaths(b?.paths ?? []), [b])
  const chapters: Chapter[] = []
  if (b) {
    chapters.push({
      id: 'question', title: 'The question',
      lead: <>“{graphView?.body?.question}”</>,
      body: <p>Asked as {PERSONAS.research}, as of {when(graphView?.asOf)}. {b.retrieval === 'graph' ? 'Graph retrieval' : 'Retrieval'} called {list(b.toolsCalled ?? [])}.</p>,
    })
    if (b.abstained) {
      chapters.push({ id: 'abstained', title: 'Abstained', tone: 'warn', lead: b.answer, body: <p>Reason: {b.abstentionReason}.</p> })
    }
    for (const [k, c] of (b.claims as J[]).entries()) {
      const focus = [
        ...c.support.filter((s: J) => s.type === 'record' && s.label === 'Position').map((s: J) => `pos:${s.id}`),
        ...(c.values?.path ?? []).map((id: string) => `party:${id}`),
        ...(c.values?.hopId ? String(c.values.hopId).split('-').map((id) => `party:${id}`) : []),
        ...(c.values?.groupId ? [`party:${c.values.groupId}`] : []),
      ]
      const spans = c.support.filter((s: J) => s.type === 'span')
      chapters.push({
        id: c.id, title: `Claim ${k + 1} · ${c.kind}`, focus: focus.length ? focus : null,
        lead: c.text,
        body: <>
          {spans.map((s: J, i: number) => <blockquote key={i}>“{s.quote}”<cite>{s.docId} page {s.page} ¶{s.paragraph} · published {s.published}</cite></blockquote>)}
          <div className="support">{c.support.filter((s: J) => s.type === 'record').map((s: J, i: number) => <span key={i} className="rec">{s.label} {s.id}</span>)}</div>
        </>,
      })
    }
    const t = ok(text)
    chapters.push({
      id: 'vector', title: 'Vector-only retrieval', tone: 'warn',
      lead: t ? t.answer : waiting(text, 'vector-only retrieval'),
      body: t && <p>Same question, persona and cutoff; nearest passages by text similarity: {[...new Set((t.retrieved as J[]).map((r) => r.docId))].join(', ')}. Similar wording is not the same company.</p>,
    })
    const r = ok(restricted)
    chapters.push({
      id: 'restricted', title: 'Another persona', tone: r?.abstained ? 'warn' : undefined, focus: [],
      lead: r ? r.answer : waiting(restricted, 'the restricted persona'),
      body: r && <p>As {PERSONAS.credit_analyst}: {r.abstained ? `abstained (${r.abstentionReason})` : 'answered'}. Same graph, same question; the gateway decides what this persona may read.</p>,
    })
  }
  const details = b && (
    <>
      <h3>Citations</h3>
      <ul className="cites">{(b.citations ?? []).map((c: J) => <li key={c.chunkId}><strong>{c.docId}</strong> page {c.page} ¶{c.paragraph} · scope {c.scope} · published {c.published}</li>)}</ul>
      <h3>Calculation</h3>
      <p className="muted">{(b.calculation ?? []).map((c: J) => c.method).join('; ') || '–'}</p>
    </>
  )
  return (
    <Story scene="E" persona="research" loaded={loaded} chapters={chapters} graph={graph} details={details}
      chips={status?.filingRemoved ? <span className="chip bad">Filing F2 removed from the document store</span> : null} />
  )
}

// ---------------------------------------------------------------- F
export function StoryF() {
  const asOf = useAsOf('F')
  const loaded = useView(asOf.current)
  const base = useBaseline('F')
  const b = ok(loaded)
  const graph = useMemo(() => (b ? incident(b) : null), [b])
  const chapters: Chapter[] = []
  if (b) {
    const [bad, good] = b.versions as J[]
    const unit = (v: J | undefined) => (v ? money(v.priceMinor / 10 ** (v.priceScale - 2), b.currency) : '–')
    const price = `price:${b.priceId}`
    const pipes = new Set<string>(b.lineage.pipelines ?? [])
    const lineIds = (b.lineage.path as string[]).map((x) => (pipes.has(x) ? `pipe:${x}` : `ds:${x}`))
    const reps = (b.reports as J[]).map((r) => `rep:${r.reportId}`)
    const pfs = (b.byPortfolio as J[]).map((p) => `pf:${p.portfolioId}`)
    const cas = (b.byClientAccount as J[]).map((c) => `ca:${c.clientAccountId}`)
    const auth = b.advisers.authorized as J[]
    const windowOnly = b.advisers.exposureWindowOnly as J[]
    const users = [...auth, ...windowOnly].map((a) => `user:${a.principalId}`)
    const hours = Math.round((Date.parse(b.exposureWindow.to) - Date.parse(b.exposureWindow.from)) / 3_600_000)
    const x = baseBody(base)
    chapters.push({
      id: 'price', title: 'The bad price', focus: [price], tone: 'bad',
      lead: <>{b.priceId} on {b.securityId} was published at {unit(bad)} on {when(bad?.observedAt)} and corrected to {unit(good)} on {when(good?.observedAt)}.</>,
      body: <p>The bad value was live for {hours} hours. The question is what it touched, and who saw it.</p>,
    })
    chapters.push({
      id: 'lineage', title: 'Lineage', focus: [price, ...lineIds],
      lead: <>It flowed {(b.lineage.path as string[]).join(' → ')}.</>,
      body: <Facts rows={(b.lineage.datasets as J[]).map((d) => [d.name, `${d.ownerTeam} · ${plural(d.hops, 'hop')} from the source`] as [string, string])} />,
    })
    chapters.push({
      id: 'reports', title: 'Reports', focus: [price, ...lineIds, ...reps],
      lead: <>{plural(reps.length, 'report')} read it: {list((b.reports as J[]).map((r) => `${r.reportId} ${r.name} (${r.ownerTeam})`))}.</>,
    })
    chapters.push({
      id: 'money', title: 'The money', focus: [...reps, ...pfs, ...cas], tone: 'bad',
      lead: <>Overstated by {money(b.overstatementMinor, b.currency)}: {(b.byPortfolio as J[]).map((p) => `${p.portfolioId} ${money(p.deltaMinor, b.currency)}`).join(', ')}.</>,
      body: <>
        {cas.length > 0 && <p>Client accounts: {(b.byClientAccount as J[]).map((c) => `${c.clientAccountId} ${pct(c.shareBps)} of ${c.portfolioId}, ${money(c.deltaMinor, b.currency)}`).join('; ')}.</p>}
        <p className="muted">{b.calculation.method}.</p>
      </>,
    })
    chapters.push({
      id: 'people', title: 'Who must hear', focus: [...pfs, ...users],
      lead: auth.length ? <>Notify {list(auth.map((a) => a.principalId))}: OpenFGA confirms each may see the affected figures today.</> : <>Nobody can see the affected figures today, so nobody is notified.</>,
      body: <>
        <ul className="replays">{auth.map((a) => <li key={a.principalId}>{a.principalId}: {(a.paths as J[]).map((p) => `${p.relation} on ${p.portfolioId}${p.viaTeam ? ` via team ${p.viaTeam}` : ''}${p.delegatedBy ? `, delegated by ${p.delegatedBy}` : ''}`).join('; ')}</li>)}</ul>
        {windowOnly.map((a) => <p key={a.principalId} className="warn">{a.principalId} {a.reason}.</p>)}
        <p className="muted">Owners to sign off: {Object.entries(b.owners as J).map(([k, v]) => `${k} (${v})`).join(', ')}. {plural(b.checks.length, 'OpenFGA check')}, model {b.checks[0]?.modelId ?? '–'}.</p>
      </>,
    })
    chapters.push({
      id: 'incumbent', title: 'The incumbent route', tone: 'warn', focus: [price, ...pfs],
      lead: x
        ? <>{x.baseline.method}: {plural(x.baseline.calls, 'call')} in {Math.round(x.baseline.ms)} ms. It finds the {money(x.baseline.overstatementMinor)} but misses {Object.entries(x.baseline.missed as J).filter(([, v]) => (v as string[]).length).map(([k, v]) => `${k} (${(v as string[]).join(', ')})`).join('; ') || 'nothing'}.</>
        : waiting(base),
      body: x?.graph && <p>The graph answers in {plural(x.graph.calls, 'call')} ({Math.round(x.graph.ms)} ms): {x.graph.method}.</p>,
    })
  }
  const details = b && (
    <div className="two">
      <div>
        <h3>By portfolio</h3>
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
        <h3>Owners to sign off</h3>
        <Table rows={Object.entries(b.owners).map(([k, v]) => ({ k, v }))} rowKey={(r) => r.k}
          cols={[{ key: 'k', label: 'Dataset or report' }, { key: 'v', label: 'Owning team' }]} />
      </div>
    </div>
  )
  return <Story scene="F" persona="data_platform" loaded={loaded} chapters={chapters} graph={graph} details={details} asOf={asOf} />
}

// ---------------------------------------------------------------- G
function atGroup(e: J | undefined): string {
  if (!e) return '…'
  const g = (e.groups ?? []).find((x: J) => x.groupId === 'AT')
  const d = (e.disputed ?? []).find((x: J) => x.groupId === 'AT')
  return `${pct(g?.bps)}${d ? ` + ${pct(d.bps)} disputed` : ''}`
}

export function StoryG() {
  const { status } = useApp()
  const views = useViews('G')
  const by = (id: string) => views.find((v) => v.id === id)
  const diff = useView(by('g.diff'))
  const e1 = ok(useView(by('g.exposure.1')))
  const e2 = ok(useView(by('g.exposure.2')))
  const c1 = ok(useView(by('g.control.1')))
  const c2 = ok(useView(by('g.control.2')))
  const a1 = ok(useView(by('g.ask.1')))
  const a2 = ok(useView(by('g.ask.2')))
  const base = useBaseline('G')
  const d = ok(diff)
  const g1 = useMemo(() => (c1 ? ownership(c1.paths ?? []) : null), [c1])
  const g2 = useMemo(() => (c2 ? ownership(c2.paths ?? []) : null), [c2])
  const chapters: Chapter[] = []
  if (d) {
    const x = baseBody(base)
    const ext = x?.externalMetric
    const under = (def: J, c: J | undefined, e: J | undefined, a: J | undefined, g: typeof g1): Chapter => {
      const cs = c ? controllers(c) : []
      return {
        id: def.definitionId, title: `Under ${def.definitionId}`, graph: g,
        tone: e?.breaches?.includes('AT') ? 'bad' : undefined,
        lead: c && e
          ? <>{cs.length ? `${list(cs.map(name))} control${cs.length === 1 ? 's' : ''} ${name(c.partyId)}` : `Nobody controls ${name(c.partyId)}`}; the Atlas group holds {atGroup(e)} of {e.portfolioId}{e.breaches.includes('AT') ? ', over the limit' : ''}.</>
          : 'Loading…',
        body: <>
          <Facts rows={[['Status', `${def.status}${def.approvedBy ? `, approved by ${def.approvedBy}` : ''}${def.proposedBy ? `, proposed by ${def.proposedBy}` : ''}`], ['Rule', def.summary]]} />
          <pre className="expr">{def.controlExpression}</pre>
          {a && <p className="muted">E’s answer under this definition {a.abstained ? `abstains (${a.abstentionReason})` : `cites ${plural((a.claims ?? []).length, 'claim')} and states ${a.definition?.definitionId ?? def.definitionId}`}.</p>}
        </>,
      }
    }
    chapters.push({
      id: 'two', title: 'Two definitions', graph: g1,
      lead: <>{list((d.changes.concepts as J[]).map((c) => c.name))} is defined two ways: {d.from.definitionId} ({d.from.status}) and {d.to.definitionId} ({d.to.status}).</>,
      body: <p>Both are Apache Ossie documents. The graph reads whichever definition a request names and says which one it used.</p>,
    })
    chapters.push(under(d.from, c1, e1, a1, g1))
    chapters.push(under(d.to, c2, e2, a2, g2))
    chapters.push({
      id: 'moved', title: 'What moved', graph: g2, tone: d.moved.length ? 'bad' : undefined,
      lead: d.moved.length
        ? <>Switching definitions moves architecture{d.moved.length === 1 ? '' : 's'} {list(d.moved)}.</>
        : <>On this run, switching definitions moves nothing: {list(d.unmoved)} give the same answer.</>,
      body: <ul className="replays">{(d.results as J[]).map((r) => (
        <li key={r.scene}><b>{r.scene}</b> {r.readsDefinition ? `reads it through ${r.toolsReadingDefinition.join(', ')}: ${r.moved ? 'moved' : 'same answer'}` : r.note}</li>
      ))}</ul>,
      actions: !status?.correctionApplied && <><span className="muted">On the seeded run nothing moves.</span> <ControlButton op="correct" label="Apply the B correction" /></>,
    })
    chapters.push({
      id: 'outside', title: 'Outside Neo4j', graph: g2,
      lead: ext
        ? <>MetricFlow, outside the graph, puts the Atlas group at {pct(ext['cf-control@1']?.groups.find((g: J) => g.groupId === 'AT')?.bps)} under @1 and {pct(ext['cf-control@2']?.groups.find((g: J) => g.groupId === 'AT')?.bps)} under @2: {ext['cf-control@1']?.matchesGraph && ext['cf-control@2']?.matchesGraph ? 'the same as the graph' : 'NOT the same as the graph'}.</>
        : waiting(base, 'the BI metric'),
      body: x && <p>Made by hand instead, the same change is {x.baseline.method}: {plural(x.baseline.systemsTouched, 'system')}, {plural(x.baseline.edits, 'edit')}, {plural(x.baseline.mismatchedFigures, 'figure')} disagreeing on the way.</p>,
    })
    chapters.push({
      id: 'provenance', title: 'Provenance', graph: g1,
      lead: <>Ossie {d.ossie.spec}; converted with {d.ossie.converter}.</>,
      body: <Facts rows={[
        [d.from.definitionId, `sha ${String(d.from.contentHash).slice(7, 19)}…`],
        [d.to.definitionId, `sha ${String(d.to.contentHash).slice(7, 19)}…`],
        ['Lossy conversions recorded', Object.entries(d.exclusions?.lossyConversions ?? {}).map(([k, v]) => `${k}: ${(v as J[]).length}`).join(' · ')],
      ]} />,
    })
  }
  const details = d && (
    <>
      <h3>What one definition change moves (GET /ontology/diff)</h3>
      <Table rows={d.results} rowKey={(r) => r.scene}
        cols={[{ key: 'scene', label: 'Architecture' }, { key: 'moved', label: 'Moved', render: (r) => (r.moved ? <span className="bad">moved</span> : 'no') },
               { key: 'toolsReadingDefinition', label: 'Tools that read the definition', render: (r) => r.toolsReadingDefinition.join(', ') || '–' },
               { key: 'note', label: 'Why' }]} />
      <h3>Changed in the Ossie documents</h3>
      <ul className="notes">{Object.entries(d.changes as J).map(([k, v]) => <li key={k}><strong>{k}</strong>: {(v as J[]).map((y) => y.name).join(', ') || 'none'}</li>)}</ul>
    </>
  )
  return <Story scene="G" persona="portfolio_risk" loaded={diff} chapters={chapters} graph={g1} details={details} />
}
