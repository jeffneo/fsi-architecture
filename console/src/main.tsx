import { StrictMode, type ComponentType } from 'react'
import { createRoot } from 'react-dom/client'
import { currentUi } from './v2/ui'

// Each console brings its own stylesheet, so only the chosen one is loaded.
async function start() {
  let Root: ComponentType
  if (currentUi() === 1) {
    await import('./styles.css')
    Root = (await import('./App')).App
  } else {
    Root = (await import('./v2/App2')).App2
  }
  createRoot(document.getElementById('root')!).render(
    <StrictMode>
      <Root />
    </StrictMode>,
  )
}

void start()
