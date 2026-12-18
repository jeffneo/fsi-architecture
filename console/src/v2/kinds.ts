// What each stage node is, from its id prefix (graph.ts builds ids as `<kind>:<id>`), and how it glows on the dark
// stage. Relationship colours from graph.ts (written for the light console) map onto the same dark palette.

import { COLORS } from '../graph'

export interface Kind {
  label: string
  color: string
}

export const KINDS: Record<string, Kind> = {
  acct: { label: 'Account', color: '#7aa2ff' },
  dev: { label: 'Device', color: '#c084fc' },
  case: { label: 'Confirmed case', color: '#ff5c7a' },
  party: { label: 'Company', color: '#34d399' },
  pos: { label: 'Position', color: '#fbbf24' },
  pf: { label: 'Portfolio', color: '#60a5fa' },
  price: { label: 'Price', color: '#ff6b6b' },
  ds: { label: 'Dataset', color: '#2dd4bf' },
  pipe: { label: 'Pipeline', color: '#94a3b8' },
  rep: { label: 'Report', color: '#f472b6' },
  ca: { label: 'Client account', color: '#fdba74' },
  user: { label: 'Person', color: '#a3e635' },
}

export const TONE = {
  ok: '#34d399',
  warn: '#fbbf24',
  bad: '#ff5c7a',
  muted: '#55607a',
  line: '#8d98b5',
}

export function kindOf(id: string): string {
  return id.slice(0, id.indexOf(':'))
}

/** Light-console colours from graph.ts → the dark stage's tones. */
export function tone(color: string | undefined, fallback = TONE.line): string {
  switch (color) {
    case COLORS.ok:
      return TONE.ok
    case COLORS.warn:
      return TONE.warn
    case COLORS.bad:
    case COLORS.case:
      return TONE.bad
    case COLORS.muted:
      return TONE.muted
    default:
      return fallback
  }
}

/** Each architecture's hue on the home constellation and behind its own stage. */
export const SCENE_HUE: Record<string, string> = {
  A: '#7aa2ff',
  B: '#34d399',
  C: '#fbbf24',
  D: '#c084fc',
  E: '#2dd4bf',
  F: '#ff6b6b',
  G: '#f472b6',
}

/** Integration statuses, best first, and how each glows. A probe answering never changes one (README "Acceptance boundary"). */
export const STATUS_ORDER = ['live verified', 'fixture only', 'configured', 'blocked', 'failed', 'unbuilt']
export const STATUS_TONE: Record<string, string> = {
  'live verified': '#34d399',
  'fixture only': '#7aa2ff',
  configured: '#c084fc',
  blocked: '#ff5c7a',
  failed: '#ff5c7a',
  unbuilt: '#55607a',
}

export type Area = 'in' | 'out' | 'above' | 'below'

/**
 * Each architecture as it stands round Neo4j on the home page. `stack` is the README heading's product list and
 * `tids` the catalog entries it names; `area` is which way its data mostly goes: sources feeding the graph on the
 * left, consumers of its answers on the right, the definitions and entitlements that govern it above.
 */
export const ARCH: Record<string, { stack: string; need: string; area: Area; tids: string[] }> = {
  A: { stack: 'Kafka and Neo4j', need: 'Catch fraud a hop away', area: 'in', tids: ['T05', 'T26', 'T70'] },
  B: { stack: 'PostgreSQL, Oracle and Db2', need: 'Know who controls whom', area: 'in', tids: ['T07', 'T72', 'T73'] },
  C: { stack: 'Spark, Databricks and Iceberg', need: 'Look through to the group', area: 'in', tids: ['T08', 'T74', 'T24', 'T25'] },
  D: { stack: 'Python, XGBoost and PyTorch', need: 'Spend a fixed review budget', area: 'out', tids: ['T06', 'T35', 'T36', 'T71'] },
  E: { stack: 'GraphRAG', need: 'Answer with citations', area: 'out', tids: ['T69', 'T06'] },
  F: { stack: 'Denodo, Trino, DataHub and OpenFGA', need: 'Trace a bad price', area: 'above', tids: ['T78', 'T77', 'T79', 'T80'] },
  G: { stack: 'Neo4j Ontology Graph Spec and Apache Ossie', need: 'Change a definition safely', area: 'above', tids: ['T81', 'T82', 'T83'] },
}

/** Where each catalog group sits round Neo4j on the integrations map, and its colour. */
export const GROUPS: Record<string, { area: Area; color: string; short: string }> = {
  'Enterprise data systems': { area: 'in', color: '#34d399', short: 'Systems of record' },
  'Data movement and service operations': { area: 'in', color: '#f472b6', short: 'Streams, lakes and pipelines' },
  'Financial platforms and standards': { area: 'in', color: '#fbbf24', short: 'Financial platforms' },
  'Analytics, modeling and user experience': { area: 'out', color: '#c084fc', short: 'Models, notebooks and apps' },
  'Runtime and graph capabilities': { area: 'out', color: '#2dd4bf', short: 'Graph capabilities' },
  'Federation, metadata and authorization': { area: 'above', color: '#ff6b6b', short: 'Federation and access' },
  'Ontology and semantic interchange': { area: 'above', color: '#f9a8d4', short: 'Definitions' },
  'Identity, release engineering and hosting': { area: 'below', color: '#93c5fd', short: 'Identity and release' },
  'Application and infrastructure foundations': { area: 'below', color: '#94a3b8', short: 'Foundations' },
}
