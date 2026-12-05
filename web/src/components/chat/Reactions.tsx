import { SmilePlus } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'

import type { Reaction } from '@/lib/api'
import { REACTION_EMOJIS, YOU } from '@/lib/reactions'
import { cn } from '@/lib/utils'

/** The 表情回应 on a bubble: small round badges over its bottom edge, one per emoji with how many (as chat apps
 * show them). Yours is outlined; a badge on a message you can react to puts yours on or takes it off. One that
 * comes while you look pops in. */
export function ReactionChips({
  reactions,
  onToggle,
  right,
}: {
  reactions: Reaction[]
  onToggle: ((emoji: string, on: boolean) => void) | null
  right: boolean
}) {
  const [before] = useState(() => new Set(reactions.map((r) => r.emoji)))
  if (!reactions.length) return null
  return (
    // `relative` without a z-index: over its own bubble (it comes after it), under the chat header and its menus.
    <div className={cn('relative -mt-2.5 flex flex-wrap gap-1 px-3', right && 'justify-end')}>
      {reactions.map((r) => {
        const mine = r.ids.includes(YOU)
        const who = `${r.names.join('、')} 贴了 ${r.emoji}`
        return (
          <button
            key={r.emoji}
            type="button"
            disabled={!onToggle}
            onClick={() => onToggle?.(r.emoji, !mine)}
            title={onToggle ? (mine ? `${who}（点一下撤掉你的）` : `${who}（点一下也贴一个）`) : who}
            aria-label={who}
            aria-pressed={mine}
            className={cn(
              'flex h-7 min-w-7 items-center justify-center gap-0.5 rounded-full border bg-card px-1.5 text-[15px] leading-none shadow-sm ring-2 ring-surface transition-colors disabled:cursor-default',
              mine ? 'border-primary/60 bg-primary/10' : 'enabled:hover:border-primary/40',
              !before.has(r.emoji) &&
                'animate-in fade-in zoom-in-50 duration-300 ease-[cubic-bezier(.34,1.56,.64,1)] motion-reduce:animate-none',
            )}
          >
            <span>{r.emoji}</span>
            {r.count > 1 && <span className="text-[11px] text-muted-foreground tabular-nums">{r.count}</span>}
          </button>
        )
      })}
    </div>
  )
}

/** The button beside a bubble that opens the picker (shown on hover; on a phone, a long press does it). */
export function ReactButton({ always, onClick }: { always: boolean; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label="贴个表情"
      title="贴个表情"
      className={cn(
        'rounded-full p-1 text-muted-foreground transition-[opacity,color] hover:text-primary focus-visible:opacity-100',
        always ? 'opacity-60 md:opacity-0 group-hover/bubble:opacity-100' : 'opacity-0 group-hover/bubble:opacity-100 max-md:hidden',
      )}
    >
      <SmilePlus className="size-3.5" />
    </button>
  )
}

/** The 16 emoji, over the bubble. Picking one you already put there takes it off. */
export function ReactionPicker({
  mine,
  right,
  onPick,
  onClose,
}: {
  mine: string[]
  right: boolean
  onPick: (emoji: string, on: boolean) => void
  onClose: () => void
}) {
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const away = (e: Event) => !box.current?.contains(e.target as Node) && onClose()
    const escape = (e: globalThis.KeyboardEvent) => e.key === 'Escape' && onClose()
    document.addEventListener('mousedown', away)
    document.addEventListener('touchstart', away)
    document.addEventListener('keydown', escape)
    box.current?.querySelector('button')?.focus({ preventScroll: true })
    return () => {
      document.removeEventListener('mousedown', away)
      document.removeEventListener('touchstart', away)
      document.removeEventListener('keydown', escape)
    }
  }, [onClose])
  return (
    <div
      ref={box}
      role="menu"
      aria-label="贴个表情"
      className={cn(
        'absolute bottom-full z-30 mb-1 grid w-max grid-cols-8 gap-0.5 rounded-2xl border bg-popover p-1.5 text-popover-foreground shadow-lg',
        'animate-in fade-in zoom-in-95 duration-150 motion-reduce:animate-none max-sm:grid-cols-6',
        right ? 'right-0 origin-bottom-right' : 'left-0 origin-bottom-left',
      )}
    >
      {REACTION_EMOJIS.map((emoji) => {
        const on = mine.includes(emoji)
        return (
          <button
            key={emoji}
            type="button"
            role="menuitemcheckbox"
            aria-checked={on}
            onClick={() => {
              onPick(emoji, !on)
              onClose()
            }}
            className={cn(
              'grid size-9 place-items-center rounded-xl text-xl transition-transform hover:bg-muted active:scale-90 motion-reduce:transition-none',
              on && 'bg-primary/15',
            )}
          >
            {emoji}
          </button>
        )
      })}
    </div>
  )
}
