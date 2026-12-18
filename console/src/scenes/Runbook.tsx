import { useState } from 'react'
import type { RunbookStep } from '../api'
import { BackendBadge } from '../components'
import { useApp } from '../state'

// Failure-injection steps (the README's "—" row) carry no architecture letter of their own.
const INJECTED = new Set(['filing-removed', 'paused'])

export function Runbook({ open }: { open: (scene: string) => void }) {
  const { catalog, status, backend, refresh } = useApp()
  const [busy, setBusy] = useState<number | null>(null)
  const [err, setErr] = useState<string | null>(null)

  async function go(i: number, s: RunbookStep) {
    setErr(null)
    if (status?.state !== s.state) {
      setBusy(i)
      try {
        await backend.control(`state/${s.state}`)
        refresh()
      } catch (e) {
        setErr((e as Error).message)
        setBusy(null)
        return
      }
      setBusy(null)
    }
    open(s.scene)
  }

  return (
    <section className="scene">
      <header className="scene-head">
        <div>
          <div className="scene-id">Guided walkthrough</div>
          <h1>Northstar Bank: one company, seven decisions</h1>
          <div className="decision">Each step names the state it needs. “Go” puts the systems in that state (a reset first) and opens the architecture.</div>
        </div>
        <div className="scene-meta"><BackendBadge result={null} /></div>
      </header>
      {err && <div className="banner error">{err}</div>}
      <table className="grid runbook">
        <thead>
          <tr><th>Step</th><th>Needs</th><th>Screen and action</th><th>What the system shows</th><th>Design question</th><th></th></tr>
        </thead>
        <tbody>
          {catalog.runbook.map((s, i) => (
            <tr key={i} className={status?.state === s.state ? '' : 'other-state'}>
              <td><strong>{INJECTED.has(s.state) ? '—' : s.scene}</strong></td>
              <td><span className={`chip ${status?.state === s.state ? 'ok' : ''}`}>{s.state}</span>{s.needs && <div className="note">{s.needs}</div>}</td>
              <td>{INJECTED.has(s.state) ? `${s.scene}: ${s.action}` : s.action}</td>
              <td>{s.sees}</td>
              <td className="ask">{s.ask}</td>
              <td><button onClick={() => go(i, s)} disabled={busy !== null}>{busy === i ? 'Setting up…' : 'Go'}</button></td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="note">
        Between steps: reset to the original snapshot after the B correction and before C; the pricing incident is part of
        the seeded run; apply the B correction again before G. A network link is a reason to look, never proof of fraud,
        control or a violation.
      </p>
    </section>
  )
}
