// Gateway responses → NVL nodes and relationships for the path viewer (T39). The console draws only what a response
// contains: the gateway has already authorized and redacted it for the persona. Each expansion is capped (MAX_PATHS);
// what is left out is counted, never silently dropped.

import type { Node, Relationship } from '@neo4j-nvl/base'
import { NAMES, money, pct } from './format'
import type { J } from './api'

export const MAX_PATHS = 25

export const COLORS = {
  account: '#5b8def',
  device: '#9b7bd4',
  case: '#d9534f',
  party: '#3d9970',
  position: '#e0a030',
  portfolio: '#2c6fbb',
  security: '#b08b4f',
  dataset: '#4aa3a3',
  pipeline: '#7a8a99',
  report: '#c0619b',
  principal: '#5f7c3b',
  client: '#8c6d3f',
  price: '#d9534f',
  muted: '#b9c0c8',
  ok: '#2e8b57',
  warn: '#d98c1f',
  bad: '#c0392b',
}

export interface Graph {
  nodes: Node[]
  rels: Relationship[]
  omitted: number
}

class Builder {
  private nodes = new Map<string, Node>()
  private rels = new Map<string, Relationship>()

  node(id: string, caption: string, color: string, extra: Partial<Node> = {}): string {
    if (!this.nodes.has(id)) this.nodes.set(id, { id, caption, color, size: 46, ...extra })
    return id
  }

  rel(from: string, to: string, type: string, caption = type, color?: string): void {
    const id = `${from}|${type}|${to}`
    if (!this.rels.has(id)) this.rels.set(id, { id, from, to, type, caption, color, width: 2 })
  }

  build(omitted = 0): Graph {
    return { nodes: [...this.nodes.values()], rels: [...this.rels.values()], omitted }
  }
}

const partyCaption = (id: string) => (NAMES[id] ? `${NAMES[id]}\n${id}` : id)

/** Architecture A: payer and payee, the device the payer used, the account linked through it and that account's case. */
export function paymentNetwork(body: J): Graph {
  const b = new Builder()
  const p = body.payment ?? {}
  if (p.payerId) {
    b.node(`acct:${p.payerId}`, p.payerId, COLORS.account)
    b.node(`acct:${p.payeeId}`, p.payeeId, COLORS.account)
    b.rel(`acct:${p.payerId}`, `acct:${p.payeeId}`, 'PAID', `${p.paymentId} ${money(p.amountMinor, p.currency)}`)
  }
  const paths: J[] = body.graph?.paths ?? []
  for (const x of paths.slice(0, MAX_PATHS)) {
    const a = b.node(`acct:${x.account}`, x.account, COLORS.account)
    const d = b.node(`dev:${x.device}`, x.device, COLORS.device)
    const l = b.node(`acct:${x.linkedAccount}`, x.linkedAccount, COLORS.account)
    const c = b.node(`case:${x.case}`, `${x.case}\nconfirmed`, COLORS.case)
    b.rel(a, d, 'USED_DEVICE')
    b.rel(l, d, 'USED_DEVICE')
    b.rel(l, c, 'HAS_CASE')
  }
  for (const f of body.exclusions?.futureCases ?? []) {
    // known only after the decision: shown greyed so the analyst sees what the as-of cut excluded
    const c = b.node(`case:${f.caseId}`, `${f.caseId}\nknown ${String(f.knownAt).slice(5, 10)}`, COLORS.muted, { disabled: true })
    if (f.via === 'direct' && p.payerId) b.rel(`acct:${p.payerId}`, c, 'HAS_CASE', 'later', COLORS.muted)
  }
  for (const h of body.exclusions?.hubDevices ?? []) {
    b.node(`dev:${h.deviceId ?? h}`, `${h.deviceId ?? h}\nhub, not expanded`, COLORS.muted, { disabled: true })
  }
  return b.build(Math.max(0, paths.length - MAX_PATHS))
}

/** Ownership hops (architecture B paths): owner → owned, stake and whether control is verified on that hop. */
export function ownership(paths: J[]): Graph {
  const b = new Builder()
  for (const path of paths.slice(0, MAX_PATHS)) {
    for (const h of path.hops ?? []) {
      const [owner, owned] = String(h.assertionId).split('-')
      b.node(`party:${owner}`, partyCaption(owner), COLORS.party)
      b.node(`party:${owned}`, partyCaption(owned), COLORS.party)
      const verified = h.verifiedControl
      const color = verified ? COLORS.ok : h.controls ? COLORS.warn : COLORS.muted
      b.rel(`party:${owner}`, `party:${owned}`, 'OWNS', `${pct(h.stakeBps)}${verified ? ' ✓ verified' : ' unverified'} · ${h.docId ?? 'no doc'} v${h.version}`, color)
    }
  }
  return b.build(Math.max(0, paths.length - MAX_PATHS))
}

/** Architecture C: portfolio → positions → issuer → ultimate group, for all groups or one selected group. */
export function exposure(body: J, groupId?: string | null): Graph {
  const b = new Builder()
  const pf = b.node(`pf:${body.portfolioId}`, body.portfolioId ?? 'portfolio', COLORS.portfolio, { size: 54 })
  const breached = new Set<string>(body.breaches ?? [])
  const disputed = new Set<string>((body.disputed ?? []).map((d: J) => d.groupId))
  const positions: J[] = (body.positions ?? []).filter((p: J) => !groupId || p.groupId === groupId || p.disputedGroupId === groupId)
  for (const p of positions.slice(0, MAX_PATHS)) {
    const pos = b.node(`pos:${p.positionId}`, `${p.securityId}\n${money(p.valueMinor, p.currency)}`, COLORS.position)
    b.rel(pf, pos, 'HOLDS')
    b.node(`party:${p.issuerId}`, partyCaption(p.issuerId), COLORS.party)
    b.rel(pos, `party:${p.issuerId}`, 'ISSUED_BY')
    // The gateway lists each path issuer first (CO, BR, AT); orient it group → … → issuer so CONTROLS points the right way.
    const chains: string[][] = (p.groupPaths ?? []).map((c: string[]) => (c.length > 1 && c[0] === p.issuerId ? [...c].reverse() : c))
    for (const chain of chains) {
      for (let i = 0; i < chain.length - 1; i++) {
        b.node(`party:${chain[i]}`, partyCaption(chain[i]), COLORS.party)
        b.node(`party:${chain[i + 1]}`, partyCaption(chain[i + 1]), COLORS.party)
        b.rel(`party:${chain[i]}`, `party:${chain[i + 1]}`, 'CONTROLS', 'controls', COLORS.ok)
      }
    }
    if (p.disputedGroupId) {
      b.node(`party:${p.disputedGroupId}`, partyCaption(p.disputedGroupId), COLORS.warn)
      b.rel(`party:${p.disputedGroupId}`, `party:${p.issuerId}`, 'CONTROL_DISPUTED', 'disputed', COLORS.warn)
    }
  }
  for (const g of body.groups ?? []) {
    const id = `party:${g.groupId}`
    b.node(id, partyCaption(g.groupId), breached.has(g.groupId) ? COLORS.bad : disputed.has(g.groupId) ? COLORS.warn : COLORS.party, {
      size: 56,
      captions: [{ value: `${NAMES[g.groupId] ?? g.groupId}\n${pct(g.bps)}${breached.has(g.groupId) ? ' over limit' : ''}` }],
    })
  }
  return b.build(Math.max(0, positions.length - MAX_PATHS))
}

/** Architecture E: the evidence path behind the answer (position → issuer, control chain with hop IDs). */
export function evidencePaths(paths: J[]): Graph {
  const b = new Builder()
  for (const p of paths.slice(0, MAX_PATHS)) {
    const chain: string[] = p.chain ?? []
    const pos = p.positionId ? b.node(`pos:${p.positionId}`, p.positionId, COLORS.position) : null
    chain.forEach((c) => b.node(`party:${c}`, partyCaption(c), COLORS.party))
    if (pos && chain.length) b.rel(pos, `party:${chain[chain.length - 1]}`, 'ISSUED_BY')
    for (let i = 0; i < chain.length - 1; i++) {
      const hop = p.hopIds?.[i] ?? ''
      b.rel(`party:${chain[i]}`, `party:${chain[i + 1]}`, 'OWNS', `${hop}${p.verifiedControl ? ' ✓' : ''}`, p.verifiedControl ? COLORS.ok : COLORS.warn)
    }
  }
  return b.build(Math.max(0, paths.length - MAX_PATHS))
}

/** Architecture F: the bad price through lineage to reports, the portfolios and client accounts they cover, and advisers. */
export function incident(body: J): Graph {
  const b = new Builder()
  const price = b.node(`price:${body.priceId}`, `${body.priceId}\n${body.securityId}`, COLORS.price, { size: 54 })
  const lin = body.lineage ?? {}
  const path: string[] = lin.path ?? []
  const pipelines = new Set<string>(lin.pipelines ?? [])
  path.forEach((x) => b.node(pipelines.has(x) ? `pipe:${x}` : `ds:${x}`, x, pipelines.has(x) ? COLORS.pipeline : COLORS.dataset))
  if (path.length) b.rel(price, `ds:${path[0]}`, 'PUBLISHED_IN')
  for (let i = 0; i < path.length - 1; i++) {
    const a = pipelines.has(path[i]) ? `pipe:${path[i]}` : `ds:${path[i]}`
    const z = pipelines.has(path[i + 1]) ? `pipe:${path[i + 1]}` : `ds:${path[i + 1]}`
    b.rel(a, z, pipelines.has(path[i]) ? 'PRODUCES' : 'INPUT_TO')
  }
  for (const r of (body.reports ?? []).slice(0, MAX_PATHS)) {
    const rep = b.node(`rep:${r.reportId}`, `${r.reportId}\n${r.name}`, COLORS.report)
    for (const f of r.fedBy ?? []) b.rel(`ds:${f}`, rep, 'FEEDS')
    for (const p of r.portfolios ?? []) b.rel(rep, b.node(`pf:${p}`, p, COLORS.portfolio), 'COVERS')
    for (const c of r.clientAccounts ?? []) b.rel(rep, b.node(`ca:${c}`, c, COLORS.client), 'COVERS')
  }
  for (const d of body.byPortfolio ?? []) b.node(`pf:${d.portfolioId}`, d.portfolioId, COLORS.portfolio, { captions: [{ value: `${d.portfolioId}\n${money(-d.deltaMinor, body.currency)}` }] })
  const adv = body.advisers ?? {}
  for (const a of adv.authorized ?? []) {
    const u = b.node(`user:${a.principalId}`, `${a.principalId}\nnotify`, COLORS.principal)
    for (const p of a.portfolios ?? []) b.rel(u, `pf:${p}`, 'MAY_VIEW', a.paths?.[0]?.relation ?? 'viewer', COLORS.ok)
  }
  for (const a of adv.exposureWindowOnly ?? []) {
    const u = b.node(`user:${a.principalId}`, `${a.principalId}\nsaw it, no access now`, COLORS.warn)
    for (const p of a.portfolios ?? []) b.rel(u, `pf:${p}`, 'COULD_VIEW', 'during window', COLORS.warn)
  }
  return b.build()
}
