import { Moon, Sun } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Tooltip } from '../../components/ui/Tooltip'
import type { Theme } from '../../lib/api'

// The viewer's choice, for this tab only: a link opened afresh always shows the theme it was shared in.
const key = (token: string) => `everydoc.shareTheme:${token}`
const saved = (token: string): Theme | null => {
  try {
    const t = sessionStorage.getItem(key(token))
    return t === 'light' || t === 'dark' ? t : null
  } catch {
    return null
  }
}

/** Light/dark switch for a share page, bottom left. The page opens in the theme it was shared in (`linkTheme`, also in
 * the address and applied before paint by index.html); a viewer's switch lasts for that tab. */
export function ShareThemeToggle({ token, linkTheme }: { token: string; linkTheme?: Theme }) {
  const [chosen, setChosen] = useState(() => saved(token))
  const [painted] = useState<Theme>(() => (document.documentElement.dataset.theme === 'light' ? 'light' : 'dark'))
  const inAddress = /[?&]theme=(dark|light)/.test(location.search)
  const theme = chosen ?? (inAddress ? painted : (linkTheme ?? painted)) // an address without it: the link's, once loaded
  useEffect(() => {
    document.documentElement.dataset.theme = theme
  }, [theme])
  const next = theme === 'dark' ? 'light' : 'dark'
  return (
    <div className="fixed bottom-4 left-4 z-30">
      <Tooltip content={next === 'light' ? 'Light theme' : 'Dark theme'}>
        <button
          type="button"
          onClick={() => {
            setChosen(next)
            try {
              sessionStorage.setItem(key(token), next)
            } catch {
              /* storage blocked: holds until reload */
            }
          }}
          aria-label={next === 'light' ? 'Switch to light theme' : 'Switch to dark theme'}
          className="grid size-9 place-items-center rounded-full border border-line bg-bg/90 text-muted shadow-[0_4px_14px_rgb(0_0_0/0.18)] backdrop-blur transition-colors hover:bg-surface hover:text-fg"
        >
          {theme === 'dark' ? <Sun size={16} aria-hidden /> : <Moon size={16} aria-hidden />}
        </button>
      </Tooltip>
    </div>
  )
}
