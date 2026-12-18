import { describe, expect, it } from 'vitest'
import { MAX_PATHS, evidencePaths, exposure, incident, ownership, paymentNetwork, type Graph } from './graph'
import { requestKey, stableStringify } from './api'

function wellFormed(g: Graph) {
  const ids = g.nodes.map((n) => n.id)
  expect(new Set(ids).size).toBe(ids.length)
  for (const r of g.rels) {
    expect(ids).toContain(r.from)
    expect(ids).toContain(r.to)
  }
}

const A = {
  payment: { paymentId: 'P7', payerId: 'A1', payeeId: 'A9', amountMinor: 125000, currency: 'USD' },
  graph: { paths: [{ account: 'A1', device: 'D9', linkedAccount: 'A2', case: 'K1' }] },
  exclusions: { hubDevices: [], futureCases: [{ caseId: 'K2', via: 'direct', knownAt: '2026-06-10T00:00:00Z' }] },
}

describe('path viewer graphs', () => {
  it('architecture A: the device path to the confirmed case, with the later case greyed out', () => {
    const g = paymentNetwork(A)
    wellFormed(g)
    expect(g.nodes.map((n) => n.id).sort()).toEqual(['acct:A1', 'acct:A2', 'acct:A9', 'case:K1', 'case:K2', 'dev:D9'])
    expect(g.nodes.find((n) => n.id === 'case:K2')?.disabled).toBe(true)
    expect(g.rels.map((r) => r.type).sort()).toEqual(['HAS_CASE', 'HAS_CASE', 'PAID', 'USED_DEVICE', 'USED_DEVICE'])
  })

  it('architecture B: hops become OWNS relationships labelled with stake and verification', () => {
    const hop = (owner: string, owned: string, stake: number, verified: boolean) => ({
      assertionId: `${owner}-${owned}`, stakeBps: stake, verifiedControl: verified, controls: verified, docId: 'F1', version: 1,
    })
    const g = ownership([{ hops: [hop('AT', 'BR', 8000, true), hop('BR', 'CO', 6000, false)] }])
    wellFormed(g)
    expect(g.rels.map((r) => r.caption)).toEqual(['80% ✓ verified · F1 v1', '60% unverified · F1 v1'])
  })

  it('caps each expansion and counts what it left out', () => {
    const many = Array.from({ length: MAX_PATHS + 7 }, (_, i) => ({ positionId: `P${i}`, chain: ['AT', `X${i}`], hopIds: [`AT-X${i}`] }))
    const g = evidencePaths(many)
    wellFormed(g)
    expect(g.omitted).toBe(7)
    expect(g.nodes.filter((n) => n.id.startsWith('pos:'))).toHaveLength(MAX_PATHS)
  })

  it('architecture C: a selected group shows only its positions', () => {
    const body = {
      portfolioId: 'FUND1', breaches: ['AT'], disputed: [],
      groups: [{ groupId: 'AT', bps: 5000 }, { groupId: 'ZZ', bps: 5000 }],
      positions: [
        { positionId: 'p1', securityId: 'S1', issuerId: 'AT', groupId: 'AT', valueMinor: 1, groupPaths: [['AT']] },
        { positionId: 'p2', securityId: 'S2', issuerId: 'CO', groupId: 'AT', valueMinor: 1, groupPaths: [['AT', 'BR', 'CO']] },
        { positionId: 'p3', securityId: 'S3', issuerId: 'ZZ', groupId: 'ZZ', valueMinor: 1, groupPaths: [['ZZ']] },
      ],
    }
    const g = exposure(body, 'AT')
    wellFormed(g)
    expect(g.nodes.filter((n) => n.id.startsWith('pos:')).map((n) => n.id)).toEqual(['pos:p1', 'pos:p2'])
    expect(g.rels.filter((r) => r.type === 'CONTROLS')).toHaveLength(2)
  })

  it('architecture C: control points from the group to the issuer whichever way the path is listed', () => {
    const position = { positionId: 'p2', securityId: 'S2', issuerId: 'CO', groupId: 'AT', valueMinor: 1 }
    const body = (groupPaths: string[][]) => ({ portfolioId: 'FUND1', breaches: [], disputed: [], groups: [], positions: [{ ...position, groupPaths }] })
    const controls = (g: ReturnType<typeof exposure>) => g.rels.filter((r) => r.type === 'CONTROLS').map((r) => `${r.from}>${r.to}`)
    const want = ['party:AT>party:BR', 'party:BR>party:CO']
    expect(controls(exposure(body([['CO', 'BR', 'AT']])))).toEqual(want) // as the gateway sends it
    expect(controls(exposure(body([['AT', 'BR', 'CO']])))).toEqual(want)
  })

  it('architecture F: lineage, reports, coverage and advisers in one graph', () => {
    const g = incident({
      priceId: 'PX7', securityId: 'S7', currency: 'USD',
      lineage: { path: ['prices_eod', 'valuation_daily', 'positions_valued'], pipelines: ['valuation_daily'] },
      reports: [{ reportId: 'R1', name: 'NAV', fedBy: ['positions_valued'], portfolios: ['FUND1'], clientAccounts: ['CA1'] }],
      byPortfolio: [{ portfolioId: 'FUND1', deltaMinor: 100 }],
      advisers: { authorized: [{ principalId: 'U1', portfolios: ['FUND1'], paths: [{ relation: 'adviser' }] }],
                  exposureWindowOnly: [{ principalId: 'U3', portfolios: ['FUND1'] }] },
    })
    wellFormed(g)
    expect(g.nodes.map((n) => n.id)).toEqual(expect.arrayContaining(['price:PX7', 'pipe:valuation_daily', 'rep:R1', 'ca:CA1', 'user:U1', 'user:U3']))
  })
})

describe('recorded run keys', () => {
  it('match services/presenter/scenes.py request_key', () => {
    // python: request_key('original', 'research', 'POST', '/research/ask', {...})
    const body = { retrieval: 'graph', question: 'Why?', asOf: '2026-06-01T12:00:00Z' }
    expect(stableStringify(body)).toBe('{"asOf":"2026-06-01T12:00:00Z","question":"Why?","retrieval":"graph"}')
    expect(requestKey('original', { persona: 'research', method: 'POST', path: '/research/ask', body })).toBe(
      'original|research|POST /research/ask|{"asOf":"2026-06-01T12:00:00Z","question":"Why?","retrieval":"graph"}',
    )
    expect(requestKey('paused', { persona: 'portfolio_risk', method: 'GET', path: '/x?a=1', body: null })).toBe('paused|portfolio_risk|GET /x?a=1|')
  })
})

describe('recorded baseline keys', () => {
  it('follow the as-of clock for B and C only', async () => {
    const { baselineKey } = await import('./api')
    expect(baselineKey('C', '2026-06-03T00:00:00Z')).toBe('C@2026-06-03T00:00:00Z')
    expect(baselineKey('F', '2026-06-03T00:00:00Z')).toBe('F')
    expect(baselineKey('B')).toBe('B')
  })
})

describe('controllers', () => {
  it('counts only control paths that reach the party', async () => {
    const { controllers } = await import('./format')
    expect(controllers({ partyId: 'CO', controlPaths: [['AT', 'BR']] })).toEqual([])
    expect(controllers({ partyId: 'CO', controlPaths: [['AT', 'BR', 'CO']] })).toEqual(['AT'])
  })
})

describe('architecture E evidence path', () => {
  it('links the position to its issuer and draws every hop', () => {
    const g = evidencePaths([{ positionId: 'H1:FUND1:S2', chain: ['AT', 'BR', 'CO'], hopIds: ['AT-BR', 'BR-CO'], controls: true, verifiedControl: true }])
    wellFormed(g)
    expect(g.rels.map((r) => r.id)).toEqual(['pos:H1:FUND1:S2|ISSUED_BY|party:CO', 'party:AT|OWNS|party:BR', 'party:BR|OWNS|party:CO'])
  })
})
