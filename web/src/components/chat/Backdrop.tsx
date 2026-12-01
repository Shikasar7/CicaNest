import { useRef, useState, type ReactNode, type RefObject } from 'react'
import { ImagePlus, Trash2 } from 'lucide-react'

import { BackdropCropper } from '@/components/chat/BackdropCropper'
import { sendBlob, sendJson } from '@/lib/api'
import {
  aspectOf,
  DEFAULT,
  frameOf,
  MAX_VEIL,
  picturePath,
  STYLES,
  type BackdropView,
  type Size,
  type StyleId,
} from '@/lib/backdrop'
import { useLive } from '@/lib/live'
import { useLiveData } from '@/lib/live-data'
import { readPicture } from '@/lib/pictures'
import { cn } from '@/lib/utils'

const PATH = '/api/chat-backdrop'
// What of the chat pane is not the messages: its header and the box you write in (px, roughly).
const AROUND_MESSAGES = 170

/** The background picked in nest, kept up to date when it is changed on any screen. */
function useBackdrop() {
  const { systemVersion } = useLive()
  const live = useLiveData<BackdropView>(PATH, [systemVersion])
  return { ...live, view: live.data ?? DEFAULT }
}

/** One background drawn to fill its (relative) parent. */
export function BackdropLayer({ view, className }: { view: BackdropView; className?: string }) {
  if (view.style === 'picture' && view.picture != null) {
    return (
      <div aria-hidden className={cn('backdrop', className)}>
        <div
          className="absolute inset-0 bg-cover bg-center"
          style={{ backgroundImage: `url("${picturePath(view.picture)}")` }}
        />
        <div className="absolute inset-0 bg-background" style={{ opacity: view.veil / 100 }} />
      </div>
    )
  }
  const style = view.style === 'picture' ? DEFAULT.style : view.style
  return <div aria-hidden className={cn('backdrop', `backdrop-${style}`, className)} />
}

/** Behind the messages of a chat: put it first in the relative box the message list scrolls in. */
export function ChatBackdrop() {
  return <BackdropLayer view={useBackdrop().view} />
}

function Tile({
  label,
  chosen,
  onClick,
  children,
}: {
  label: string
  chosen: boolean
  onClick: () => void
  children: ReactNode
}) {
  return (
    <button
      type="button"
      role="radio"
      aria-checked={chosen}
      onClick={onClick}
      className="group flex flex-col items-center gap-1.5 text-xs text-muted-foreground"
    >
      <span
        className={cn(
          'relative block aspect-[4/3] w-full overflow-hidden rounded-xl bg-background ring-1 ring-border transition-shadow group-hover:ring-primary/50',
          chosen && 'ring-2 ring-primary group-hover:ring-primary',
        )}
      >
        {children}
      </span>
      <span className={cn(chosen && 'font-medium text-primary')}>{label}</span>
    </button>
  )
}

/** Two little bubbles, to see how what is said reads on a background. */
function Bubbles() {
  return (
    <span className="absolute inset-x-2 bottom-2 flex flex-col gap-1">
      <span className="h-2.5 w-3/5 rounded-full border bg-card" />
      <span className="ml-auto h-2.5 w-2/5 rounded-full bg-primary" />
    </span>
  )
}

/** 聊天背景 in 设置: one of the styles, or a picture of your own cut to the chat's shape. `pane` is the
 * settings pane, which takes the chat's place: the crop frame takes its shape. */
export function BackdropSettings({ pane }: { pane: RefObject<HTMLElement | null> }) {
  const { data, view: shown, reload } = useBackdrop()
  // What was just saved, shown until nest's next answer (which also brings changes from other screens).
  const [mine, setMine] = useState<{ view: BackdropView; over: BackdropView | null } | null>(null)
  const view = mine && mine.over === data ? mine.view : shown
  const [cropping, setCropping] = useState<{ src: string; frame: Size } | null>(null)
  const [veil, setVeil] = useState<number | null>(null) // being dragged, not saved yet
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const input = useRef<HTMLInputElement>(null)
  const box = useRef<HTMLDivElement>(null)

  const run = async (action: () => Promise<BackdropView>) => {
    setBusy(true)
    setError('')
    try {
      setMine({ view: await action(), over: data })
      setCropping(null)
      reload()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
      setVeil(null)
    }
  }
  const choose = (style: StyleId | 'picture') => void run(() => sendJson<BackdropView>('PUT', PATH, { style }))
  const pick = async (file: File | undefined) => {
    if (!file) return
    setError('')
    try {
      const src = await readPicture(file)
      const where = pane.current?.getBoundingClientRect()
      const aspect = aspectOf(where?.width ?? 0, (where?.height ?? 0) - AROUND_MESSAGES)
      setCropping({ src, frame: frameOf(aspect, box.current?.clientWidth ?? 400) })
    } catch (e) {
      setError((e as Error).message)
    }
  }
  const saveVeil = (value: number) => {
    if (value === view.veil) setVeil(null)
    else void run(() => sendJson<BackdropView>('PUT', PATH, { veil: value }))
  }
  const veilNow = veil ?? view.veil
  const hasPicture = view.picture != null

  return (
    <div ref={box} className="space-y-4">
      {cropping ? (
        <BackdropCropper
          src={cropping.src}
          frame={cropping.frame}
          veil={veilNow}
          onVeil={setVeil}
          busy={busy}
          onCancel={() => {
            setCropping(null)
            setVeil(null)
          }}
          onPickAnother={() => input.current?.click()}
          onConfirm={(picture) =>
            void run(async () => {
              const saved = await sendBlob<BackdropView>(`${PATH}/picture`, picture)
              return veilNow === saved.veil ? saved : sendJson<BackdropView>('PUT', PATH, { veil: veilNow })
            })
          }
          onError={setError}
        />
      ) : (
        <>
          <div role="radiogroup" aria-label="聊天背景" className="grid grid-cols-3 gap-3 sm:grid-cols-4">
            {STYLES.map((style) => (
              <Tile key={style.id} label={style.name} chosen={view.style === style.id} onClick={() => choose(style.id)}>
                <BackdropLayer view={{ ...DEFAULT, style: style.id }} />
                <Bubbles />
              </Tile>
            ))}
            <Tile
              label={hasPicture ? '我的图' : '上传图片'}
              chosen={view.style === 'picture'}
              onClick={() => (hasPicture ? choose('picture') : input.current?.click())}
            >
              {hasPicture ? (
                <>
                  <BackdropLayer view={{ ...view, style: 'picture', veil: veilNow }} />
                  <Bubbles />
                </>
              ) : (
                <span className="absolute inset-0 grid place-items-center rounded-xl border-2 border-dashed border-border text-muted-foreground">
                  <ImagePlus className="size-5" />
                </span>
              )}
            </Tile>
          </div>
          {hasPicture && (
            <div className="space-y-3 rounded-xl border bg-card/60 p-3">
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => input.current?.click()}
                  className="flex items-center gap-1.5 rounded-full border px-3.5 py-1.5 text-sm hover:bg-muted disabled:opacity-50"
                >
                  <ImagePlus className="size-4" />
                  换一张
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void run(() => sendJson<BackdropView>('DELETE', `${PATH}/picture`))}
                  className="flex items-center gap-1.5 rounded-full px-3.5 py-1.5 text-sm text-muted-foreground hover:bg-muted hover:text-foreground disabled:opacity-50"
                >
                  <Trash2 className="size-4" />
                  删掉我的图
                </button>
              </div>
              <label className="flex max-w-md items-center gap-3 text-xs text-muted-foreground">
                <span className="shrink-0">清楚</span>
                <input
                  type="range"
                  min={0}
                  max={MAX_VEIL}
                  step={5}
                  value={veilNow}
                  aria-label="图片淡一点"
                  disabled={busy}
                  onChange={(e) => setVeil(Number(e.target.value))}
                  onPointerUp={(e) => saveVeil(Number(e.currentTarget.value))}
                  onKeyUp={(e) => saveVeil(Number(e.currentTarget.value))}
                  className="h-1 w-full cursor-pointer accent-primary"
                />
                <span className="shrink-0">淡一点</span>
              </label>
            </div>
          )}
          <p className="text-xs text-muted-foreground">私聊和桌面群都用这个；换了以后每台设备上都一样。</p>
        </>
      )}
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
      <input
        ref={input}
        type="file"
        accept="image/png,image/jpeg,image/webp,image/gif"
        hidden
        onChange={(e) => {
          void pick(e.target.files?.[0])
          e.target.value = ''
        }}
      />
    </div>
  )
}
