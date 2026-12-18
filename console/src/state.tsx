import { createContext, useContext, useEffect, useState } from 'react'
import type { Backend, Catalog, J, Result, ViewDef } from './api'

export interface Drawer {
  title: string
  result: Result
}

export interface Ctx {
  backend: Backend
  catalog: Catalog
  status: J | null
  statusError: string | null
  tick: number
  refresh: () => void
  showBaseline: boolean
  setShowBaseline: (v: boolean) => void
  drawer: Drawer | null
  setDrawer: (d: Drawer | null) => void
  useRecorded: () => void
  useLive: () => void
}

export const AppContext = createContext<Ctx | null>(null)

export function useApp(): Ctx {
  const c = useContext(AppContext)
  if (!c) throw new Error('AppContext missing')
  return c
}

export interface Loaded {
  result: Result | null
  loading: boolean
  error: string | null
}

/** Fetch one catalog view; refetches when the backend, the run state (tick) or the view changes. */
export function useView(view: ViewDef | undefined): Loaded {
  const { backend, tick } = useApp()
  const [s, set] = useState<Loaded>({ result: null, loading: true, error: null })
  useEffect(() => {
    if (!view) return
    let live = true
    set((p) => ({ ...p, loading: true, error: null }))
    backend
      .view(view)
      .then((result) => live && set({ result, loading: false, error: null }))
      .catch((e: Error) => live && set({ result: null, loading: false, error: e.message }))
    return () => {
      live = false
    }
  }, [backend, tick, view])
  return s
}

/** The incumbent method's answer for an architecture, fetched only while the baseline toggle is on. */
export function useBaseline(scene: string, asOf?: string | null): Loaded {
  const { backend, tick, showBaseline } = useApp()
  const [s, set] = useState<Loaded>({ result: null, loading: false, error: null })
  useEffect(() => {
    if (!showBaseline) return
    let live = true
    set((p) => ({ ...p, loading: true, error: null }))
    backend
      .baseline(scene, asOf)
      .then((result) => live && set({ result, loading: false, error: null }))
      .catch((e: Error) => live && set({ result: null, loading: false, error: e.message }))
    return () => {
      live = false
    }
  }, [backend, tick, scene, asOf, showBaseline])
  return s
}

export function useViews(sceneId: string): ViewDef[] {
  const { catalog } = useApp()
  return catalog.scenes.find((s) => s.id === sceneId)?.views ?? []
}

