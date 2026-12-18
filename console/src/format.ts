// Display helpers. Money arrives in minor units (cents) as integers; shares in basis points.

export function money(minor: number | null | undefined, currency = 'USD'): string {
  if (minor === null || minor === undefined) return '–'
  return new Intl.NumberFormat('en-US', { style: 'currency', currency, maximumFractionDigits: 2 }).format(minor / 100)
}

export function compactMoney(minor: number | null | undefined, currency = 'USD'): string {
  if (minor === null || minor === undefined) return '–'
  return new Intl.NumberFormat('en-US', { style: 'currency', currency, notation: 'compact', maximumFractionDigits: 1 }).format(
    minor / 100,
  )
}

export function pct(bps: number | null | undefined): string {
  if (bps === null || bps === undefined) return '–'
  return `${(bps / 100).toFixed(bps % 100 === 0 ? 0 : 2)}%`
}

export function ratio(x: number | null | undefined, digits = 3): string {
  if (x === null || x === undefined || Number.isNaN(x)) return '–'
  return x.toFixed(digits)
}

/** 2026-06-01T12:00:00Z → "Jun 1, 2026 12:00 UTC" (always UTC: the fixture's cutoffs are UTC). */
export function when(iso: string | null | undefined): string {
  if (!iso) return '–'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  const date = d.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC' })
  const time = d.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', timeZone: 'UTC' })
  return `${date} ${time} UTC`
}

export function day(iso: string | null | undefined): string {
  if (!iso) return '–'
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' })
}

export const PERSONAS: Record<string, string> = {
  fraud_analyst: 'Fraud analyst',
  credit_analyst: 'Credit analyst (KYC)',
  portfolio_risk: 'Portfolio risk',
  research: 'Research',
  data_platform: 'Data platform',
}

export const NAMES: Record<string, string> = {
  AT: 'Atlas Holdings',
  BR: 'Bridge Group',
  CO: 'Coral Components',
  ZZ: 'Zenith Tools',
}

/** Who controls a party: the tops of the control paths that reach it (a path can stop short of the party). */
export function controllers(body: { partyId?: string; controlPaths?: string[][] }): string[] {
  return [...new Set((body.controlPaths ?? []).filter((p) => p[p.length - 1] === body.partyId).map((p) => p[0]))]
}

export function party(id: string): string {
  return NAMES[id] ? `${NAMES[id]} (${id})` : id
}
