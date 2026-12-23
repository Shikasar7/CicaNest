import { useEffect, useState, type ComponentType } from 'react'

/** Declare once at module scope. Show the view as soon as its import resolves:
 * a Suspense fallback can otherwise hold even local page switches for ~300ms. */
export function deferView<Props extends object>(
  load: () => Promise<ComponentType<Props>>,
  back?: (props: Props) => void,
) {
  let cached: ComponentType<Props> | null = null

  return function ViewBoundary(props: Props) {
    const [View, setView] = useState<ComponentType<Props> | null>(() => cached)
    const [failed, setFailed] = useState(false)
    useEffect(() => {
      if (View) return
      let active = true
      load().then(
        (loaded) => {
          cached = loaded
          if (active) setView(() => loaded)
        },
        (error) => {
          console.error('页面加载失败', error)
          if (active) setFailed(true)
        },
      )
      return () => {
        active = false
      }
    }, [View])

    if (View) return <View {...props} />
    // After an upgrade an older window may refer to assets that no longer exist.
    // Keep the rest of the window usable; never reload over someone's draft.
    return (
      <div role={failed ? 'alert' : 'status'} className="m-auto flex flex-wrap items-center gap-3 px-4 py-6 text-sm">
        {failed ? (
          <>
            <span>这个页面没能打开。请确认连接正常后刷新页面。</span>
            <button type="button" className="text-primary underline" onClick={() => window.location.reload()}>
              刷新页面
            </button>
          </>
        ) : (
          <span className="text-muted-foreground">正在加载…</span>
        )}
        {back && (
          <button type="button" className="text-primary underline" onClick={() => back(props)}>
            返回聊天
          </button>
        )}
      </div>
    )
  }
}
