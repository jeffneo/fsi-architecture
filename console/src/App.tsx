import { useCallback, useEffect, useMemo, useState, type ComponentType } from 'react'
import { LiveBackend, listRecordings, loadRecording, type Backend, type Catalog, type J, type RecordingInfo } from './api'
import { SourceDrawer } from './components'
import { setUi } from './v2/ui'
import { when } from './format'
import { AppContext, type Ctx, type Drawer } from './state'
import { ControlButton } from './scenes/controls'
import { Integrations } from './scenes/Integrations'
import { Runbook } from './scenes/Runbook'
import { SceneA } from './scenes/SceneA'
import { SceneB } from './scenes/SceneB'
import { SceneC } from './scenes/SceneC'
import { SceneD } from './scenes/SceneD'
import { SceneE } from './scenes/SceneE'
import { SceneF } from './scenes/SceneF'
import { SceneG } from './scenes/SceneG'

const SCREENS: Record<string, ComponentType> = { A: SceneA, B: SceneB, C: SceneC, D: SceneD, E: SceneE, F: SceneF, G: SceneG }

function route(): string {
  return window.location.hash.replace(/^#\/?/, '') || 'runbook'
}

function StateBar({ status }: { status: J | null }) {
  if (!status) return null
  return (
    <div className="statebar">
      <span className={`chip state-${status.state}`}>state: {status.state ?? 'not seeded'}</span>
      {status.paused && <span className="chip bad">ingestion paused · {status.pendingEvents} waiting</span>}
      {status.filingRemoved && <span className="chip bad">filing F2 removed</span>}
      <ControlButton op="reset" label="Reset to snapshot" />
      {!status.correctionWritten && <ControlButton op="correct" label="B correction" />}
      {status.paused ? <ControlButton op="faults/resume-ingestion" label="Resume ingestion" /> : <ControlButton op="faults/pause-ingestion" label="Pause ingestion" danger />}
      {!status.filingRemoved && <ControlButton op="faults/remove-filing" label="Remove filing" danger />}
    </div>
  )
}

export function App() {
  const live = useMemo(() => new LiveBackend(), [])
  const [backend, setBackend] = useState<Backend>(live)
  const [catalog, setCatalog] = useState<Catalog | null>(null)
  const [status, setStatus] = useState<J | null>(null)
  const [statusError, setStatusError] = useState<string | null>(null)
  const [tick, setTick] = useState(0)
  const [showBaseline, setShowBaseline] = useState(false)
  const [drawer, setDrawer] = useState<Drawer | null>(null)
  const [recordings, setRecordings] = useState<RecordingInfo[]>([])
  const [screen, setScreen] = useState(route())

  useEffect(() => {
    const on = () => setScreen(route())
    window.addEventListener('hashchange', on)
    return () => window.removeEventListener('hashchange', on)
  }, [])

  useEffect(() => {
    listRecordings().then(setRecordings).catch(() => setRecordings([]))
  }, [])

  useEffect(() => {
    backend.catalog().then(setCatalog).catch((e: Error) => setStatusError(e.message))
  }, [backend])

  useEffect(() => {
    let alive = true
    const load = () =>
      backend
        .status()
        .then((s) => alive && (setStatus(s), setStatusError(s.gateway && !s.gateway.up ? `gateway unreachable: ${s.gateway.error}` : null)))
        .catch((e: Error) => alive && setStatusError(`console service unreachable: ${e.message}`))
    load()
    const t = backend.mode === 'live' ? window.setInterval(load, 10_000) : undefined
    return () => {
      alive = false
      window.clearInterval(t)
    }
  }, [backend, tick])

  const refresh = useCallback(() => setTick((t) => t + 1), [])
  const useRecorded = useCallback(async () => {
    if (!recordings.length) return
    setBackend(await loadRecording(recordings[0].id))
  }, [recordings])
  const useLive = useCallback(() => setBackend(live), [live])

  async function pick(id: string) {
    setDrawer(null)
    setBackend(id === 'live' ? live : await loadRecording(id))
  }

  if (!catalog) {
    return (
      <div className="boot">
        <h1>Connected Finance</h1>
        <p>{statusError ? `Cannot reach the console service: ${statusError}. Run make console.` : 'Loading…'}</p>
      </div>
    )
  }

  const ctx: Ctx = { backend, catalog, status, statusError, tick, refresh, showBaseline, setShowBaseline, drawer, setDrawer, useRecorded, useLive }
  const Screen = SCREENS[screen.replace('scene/', '')]
  const open = (s: string) => (window.location.hash = `#/scene/${s}`)

  return (
    <AppContext.Provider value={ctx}>
      <div className={`app ${backend.mode}`}>
        <header className="top">
          <div className="brand">Connected Finance <span>· Northstar Bank · run {catalog.run}</span></div>
          <StateBar status={status} />
          <button className="link new-ui" onClick={() => setUi(2)}>New console ✦</button>
          <label className="mode">
            Backend{' '}
            <select value={backend.mode === 'live' ? 'live' : backend.recording!.id} onChange={(e) => pick(e.target.value)}>
              <option value="live">Live systems</option>
              {recordings.map((r) => (
                <option key={r.id} value={r.id}>Recorded run {when(r.recordedAt)} · {r.build.commit.slice(0, 7)}{r.build.dirty ? '+' : ''}</option>
              ))}
            </select>
          </label>
        </header>
        {backend.mode === 'recorded' && (
          <div className="banner recorded-banner">
            Recorded run from {when(backend.recording!.recordedAt)}, build {backend.recording!.build.commit.slice(0, 7)}
            {backend.recording!.build.dirty ? ' with uncommitted changes' : ''}. Nothing on screen comes from the running systems; the controls switch between recorded states.
          </div>
        )}
        {backend.mode === 'live' && statusError && (
          <div className="banner error">
            {statusError}.{' '}
            {recordings.length ? <button onClick={useRecorded}>Switch to the recorded run from {when(recordings[0].recordedAt)}</button> : 'No recording on disk: run make record.'}
          </div>
        )}
        <div className="body">
          <nav className="nav">
            <a className={screen === 'runbook' ? 'on' : ''} href="#/runbook">Walkthrough</a>
            {catalog.scenes.map((s) => (
              <a key={s.id} className={screen === `scene/${s.id}` ? 'on' : ''} href={`#/scene/${s.id}`}>
                <span className="nav-id">{s.id}</span> {s.title}
              </a>
            ))}
            <a className={screen === 'integrations' ? 'on' : ''} href="#/integrations">Integration health</a>
          </nav>
          <main className="main">
            {screen === 'runbook' ? <Runbook open={open} /> : screen === 'integrations' ? <Integrations /> : Screen ? <Screen key={`${screen}-${backend.mode}`} /> : <div>Unknown screen</div>}
          </main>
          <SourceDrawer />
        </div>
      </div>
    </AppContext.Provider>
  )
}
