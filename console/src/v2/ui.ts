// Which console to show: v2 by default, v1 ("classic") on request. ?ui=1 or ?ui=2 in the URL picks one and is
// remembered in this browser; the section menu (v2) and the header link (v1) switch between them.

export type Ui = 1 | 2

const KEY = 'cf-console-ui'

export function currentUi(): Ui {
  const q = new URLSearchParams(window.location.search).get('ui')
  if (q === '1' || q === '2') {
    window.localStorage.setItem(KEY, q)
    return Number(q) as Ui
  }
  return window.localStorage.getItem(KEY) === '1' ? 1 : 2
}

export function setUi(ui: Ui): void {
  window.localStorage.setItem(KEY, String(ui))
  const url = new URL(window.location.href)
  if (url.searchParams.has('ui')) {
    url.searchParams.delete('ui')
    window.location.replace(url.toString())
  } else window.location.reload()
}

export function useUi() {
  return { setUi }
}
