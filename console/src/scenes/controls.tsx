import { useState } from 'react'
import type { ControlOp } from '../api'
import { useApp } from '../state'

/** One demo control. Live: changes the systems through the presenter service. Recorded: switches recorded state. */
export function ControlButton({ op, label, danger }: { op: ControlOp; label: string; danger?: boolean }) {
  const { backend, refresh } = useApp()
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  async function go() {
    setBusy(true)
    setErr(null)
    try {
      await backend.control(op)
      refresh()
    } catch (e) {
      setErr((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <span className="control">
      <button className={danger ? 'danger' : ''} onClick={go} disabled={busy}>{busy ? `${label}…` : label}</button>
      {err && <span className="err">{err}</span>}
    </span>
  )
}
