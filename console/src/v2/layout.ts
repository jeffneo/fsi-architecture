// Deterministic layout for the v2 stage. Small graphs (the fixture's answers are tens of nodes at most), so a layered
// start followed by a few hundred steps of a plain force model is cheap and gives the same picture on every load.

import type { Graph } from '../graph'

export interface Point {
  x: number
  y: number
}

/** Seeded PRNG (mulberry32): the same seed always gives the same stars, orbs and jitter. */
export function rng(seed: number): () => number {
  let a = seed >>> 0
  return () => {
    a = (a + 0x6d2b79f5) >>> 0
    let t = a
    t = Math.imul(t ^ (t >>> 15), t | 1)
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61)
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

export function hash(s: string): number {
  let h = 2166136261
  for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 16777619)
  return h >>> 0
}

/** Longest-path layer from the sources, so edges mostly run left to right. Cycles fall back to their first visit. */
function layers(ids: string[], edges: [string, string][]): Map<string, number> {
  const incoming = new Map(ids.map((id) => [id, 0]))
  const out = new Map<string, string[]>(ids.map((id) => [id, []]))
  for (const [a, b] of edges) {
    if (a === b || !out.has(a) || !incoming.has(b)) continue
    out.get(a)!.push(b)
    incoming.set(b, incoming.get(b)! + 1)
  }
  const layer = new Map<string, number>()
  const queue = ids.filter((id) => incoming.get(id) === 0)
  if (!queue.length && ids.length) queue.push(ids[0])
  queue.forEach((id) => layer.set(id, 0))
  const seen = new Map<string, number>()
  while (queue.length) {
    const id = queue.shift()!
    for (const n of out.get(id)!) {
      const visits = (seen.get(n) ?? 0) + 1
      seen.set(n, visits)
      if (visits > ids.length) continue // cycle guard
      const next = layer.get(id)! + 1
      if ((layer.get(n) ?? -1) < next) {
        layer.set(n, next)
        queue.push(n)
      }
    }
  }
  ids.forEach((id) => layer.has(id) || layer.set(id, 0))
  // A source that only feeds something deep in the graph (a person with access to a portfolio at the end of a
  // lineage) sits just before what it feeds, not back at the start.
  for (const id of ids) {
    const targets = out.get(id)!
    if (incoming.get(id) === 0 && targets.length) layer.set(id, Math.max(0, Math.min(...targets.map((t) => layer.get(t)!)) - 1))
  }
  return layer
}

/**
 * Positions in an abstract plane, roughly 1 unit = 1 px at a 1200 px wide stage. Layers spread along x, members of a
 * layer along y, then springs (edges), repulsion (all pairs) and a weak pull back to each node's layer settle it.
 */
export function layout(graph: Pick<Graph, 'nodes' | 'rels'>, seed = 7): Map<string, Point> {
  const ids = graph.nodes.map((n) => n.id)
  const edges: [string, string][] = graph.rels.map((r) => [r.from, r.to])
  const layer = layers(ids, edges)
  const depth = Math.max(0, ...layer.values())
  const gapX = depth ? Math.min(240, 900 / depth) : 0
  const byLayer = new Map<number, string[]>()
  for (const id of ids) byLayer.set(layer.get(id)!, [...(byLayer.get(layer.get(id)!) ?? []), id])
  const r = rng(seed)
  const pos = new Map<string, Point>()
  for (const [l, members] of byLayer) {
    const gapY = Math.min(150, 560 / Math.max(1, members.length))
    members.forEach((id, i) =>
      pos.set(id, { x: l * gapX + (r() - 0.5) * 30, y: (i - (members.length - 1) / 2) * gapY + (r() - 0.5) * 30 }),
    )
  }
  const anchorX = new Map(ids.map((id) => [id, layer.get(id)! * gapX]))
  const ideal = 170
  for (let step = 0; step < 320; step++) {
    const cool = 1 - step / 320
    const force = new Map(ids.map((id) => [id, { x: 0, y: 0 }]))
    for (let i = 0; i < ids.length; i++) {
      for (let j = i + 1; j < ids.length; j++) {
        const a = pos.get(ids[i])!
        const b = pos.get(ids[j])!
        let dx = a.x - b.x
        let dy = a.y - b.y
        let d2 = dx * dx + dy * dy
        if (d2 < 1) {
          dx = r() - 0.5
          dy = r() - 0.5
          d2 = 1
        }
        const f = (ideal * ideal) / d2
        const d = Math.sqrt(d2)
        force.get(ids[i])!.x += (dx / d) * f
        force.get(ids[i])!.y += (dy / d) * f
        force.get(ids[j])!.x -= (dx / d) * f
        force.get(ids[j])!.y -= (dy / d) * f
      }
    }
    for (const [a, b] of edges) {
      if (a === b || !pos.has(a) || !pos.has(b)) continue
      const p = pos.get(a)!
      const q = pos.get(b)!
      const dx = q.x - p.x
      const dy = q.y - p.y
      const d = Math.max(1, Math.sqrt(dx * dx + dy * dy))
      const f = (d - ideal) * 0.08
      force.get(a)!.x += (dx / d) * f
      force.get(a)!.y += (dy / d) * f
      force.get(b)!.x -= (dx / d) * f
      force.get(b)!.y -= (dy / d) * f
    }
    for (const id of ids) {
      const p = pos.get(id)!
      const f = force.get(id)!
      f.x += (anchorX.get(id)! - p.x) * 0.06
      f.y += -p.y * 0.01
      const len = Math.sqrt(f.x * f.x + f.y * f.y)
      const cap = 18 * cool + 1
      const k = len > cap ? cap / len : 1
      p.x += f.x * k
      p.y += f.y * k
    }
  }
  return pos
}

export interface Box {
  minX: number
  minY: number
  width: number
  height: number
}

export function bounds(points: Iterable<Point>, pad = 90): Box {
  let minX = Infinity
  let minY = Infinity
  let maxX = -Infinity
  let maxY = -Infinity
  for (const p of points) {
    minX = Math.min(minX, p.x)
    minY = Math.min(minY, p.y)
    maxX = Math.max(maxX, p.x)
    maxY = Math.max(maxY, p.y)
  }
  if (!Number.isFinite(minX)) return { minX: -300, minY: -200, width: 600, height: 400 }
  // a sensible minimum, so a two-node answer is not blown up to fill the screen
  const w = Math.max(maxX - minX, 620)
  const h = Math.max(maxY - minY, 360)
  const cx = (minX + maxX) / 2
  const cy = (minY + maxY) / 2
  return { minX: cx - w / 2 - pad, minY: cy - h / 2 - pad, width: w + 2 * pad, height: h + 2 * pad }
}
