import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Copy, Eye, EyeOff, LoaderCircle, Pencil, Scissors, Undo2 } from 'lucide-react'

import { Textarea } from '@/components/ui/textarea'
import { copyText } from '@/lib/clipboard'
import { cn } from '@/lib/utils'

/** 上下文管理 in the chat window: what she reads of the chat, changed by hand. Out of sight until you
 * right-click a message (on a computer): it is seldom needed, so the chat looks as it always did. */
export type ContextChange = { text?: string; hidden?: boolean }

/** The menu a right-click on a message opens, where you clicked. */
export function MessageMenu({
  at,
  name,
  words,
  editable,
  hidden,
  topicHere,
  onEdit,
  onHide,
  onTopic,
  onClose,
}: {
  at: { x: number; y: number }
  /** Hers: 「不让棠看到」. */
  name: string
  /** What 复制 copies; '' for a message without words (a picture, a 表情包). */
  words: string
  editable: boolean
  hidden: boolean
  /** The 新话题 starts at this message. */
  topicHere: boolean
  onEdit: () => void
  onHide: () => void
  onTopic: () => void
  onClose: () => void
}) {
  const box = useRef<HTMLDivElement>(null)
  const [place, setPlace] = useState(at)
  useLayoutEffect(() => {
    const el = box.current
    if (!el) return
    const { width, height } = el.getBoundingClientRect()
    setPlace({
      x: Math.max(8, Math.min(at.x, window.innerWidth - width - 8)),
      y: Math.max(8, Math.min(at.y, window.innerHeight - height - 8)),
    })
  }, [at])
  useEffect(() => {
    const away = (e: MouseEvent) => !box.current?.contains(e.target as Node) && onClose()
    const escape = (e: globalThis.KeyboardEvent) => e.key === 'Escape' && onClose()
    document.addEventListener('mousedown', away)
    document.addEventListener('keydown', escape)
    document.addEventListener('scroll', onClose, true)
    window.addEventListener('blur', onClose)
    window.addEventListener('resize', onClose)
    return () => {
      document.removeEventListener('mousedown', away)
      document.removeEventListener('keydown', escape)
      document.removeEventListener('scroll', onClose, true)
      window.removeEventListener('blur', onClose)
      window.removeEventListener('resize', onClose)
    }
  }, [onClose])
  const copy = words ? [{ label: '复制', Icon: Copy, onClick: () => void copyText(words).catch(() => {}) }] : []
  const actions = [
    ...(editable ? [{ label: '改这句', Icon: Pencil, onClick: onEdit }] : []),
    { label: hidden ? `让${name}看到` : `不让${name}看到`, Icon: hidden ? Eye : EyeOff, onClick: onHide },
    topicHere
      ? { label: '取消新话题', Icon: Undo2, onClick: onTopic }
      : { label: '从这里开新话题', Icon: Scissors, onClick: onTopic },
  ]
  const all = [...copy, ...actions]
  const item = ({ label, Icon, onClick }: (typeof all)[number]) => (
    <button
      key={label}
      type="button"
      role="menuitem"
      autoFocus={label === all[0].label}
      onClick={() => {
        onClose()
        onClick()
      }}
      className="flex w-full items-center gap-2.5 rounded-xl px-3 py-1.5 text-left text-sm outline-none hover:bg-muted focus-visible:bg-muted"
    >
      <Icon className="size-4 text-muted-foreground" />
      {label}
    </button>
  )
  // On the page itself: a bubble (or the chat around it) may move what `fixed` is fixed to.
  return createPortal(
    <div
      ref={box}
      role="menu"
      style={{ left: place.x, top: place.y }}
      className="fixed z-50 w-48 overflow-hidden rounded-2xl border bg-popover p-1 text-popover-foreground shadow-lg animate-in fade-in zoom-in-95 duration-100 motion-reduce:animate-none"
    >
      {copy.map(item)}
      {copy.length > 0 && <div role="separator" className="mx-2 my-1 h-px bg-border" />}
      <p className="px-3 pt-1.5 pb-1 text-[11px] text-muted-foreground">{name}回话时读的聊天</p>
      {actions.map(item)}
    </div>,
    document.body,
  )
}

/** 改这句, in place of the bubble's words. Enter saves, Shift+Enter starts a new line, Esc leaves it. */
export function EditWords({
  text,
  mine,
  onSave,
  onCancel,
}: {
  text: string
  mine: boolean
  /** Answers what went wrong, '' when it went through. */
  onSave: (text: string) => Promise<string>
  onCancel: () => void
}) {
  const [draft, setDraft] = useState(text)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const save = async () => {
    if (busy || !draft.trim() || draft === text) return
    setBusy(true)
    const problem = await onSave(draft)
    setBusy(false)
    if (problem) setError(problem)
    else onCancel()
  }
  return (
    <div className={cn('flex w-[min(28rem,100%)] flex-col gap-1', mine && 'items-end')}>
      <Textarea
        value={draft}
        autoFocus
        maxLength={4000}
        onFocus={(e) => e.currentTarget.setSelectionRange(draft.length, draft.length)}
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Escape') onCancel()
          if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault()
            void save()
          }
        }}
        className="min-h-16 rounded-[20px] bg-card px-4 py-2.5 text-[15px] leading-relaxed"
      />
      <div className="flex items-center gap-2 px-2 text-[11px] text-muted-foreground">
        {busy && <LoaderCircle className="size-3 animate-spin" />}
        {error ? <span className="text-destructive">{error}</span> : <span>只改 nest 里的记录，发出去的不变</span>}
        <button type="button" disabled={busy} onClick={() => void save()} className="hover:text-primary">
          保存
        </button>
        <button type="button" disabled={busy} onClick={onCancel} className="hover:text-primary">
          取消
        </button>
      </div>
    </div>
  )
}

/** Where the 新话题 starts: a quiet line across the chat. */
export function TopicLine({ name, onCancel }: { name: string; onCancel: () => void }) {
  return (
    <li className="mt-3 flex items-center gap-3 px-6 text-[11px] text-muted-foreground/80">
      <span className="h-px flex-1 bg-border" />
      <span className="shrink-0">
        新话题，之前的{name}不再看 ·{' '}
        <button type="button" onClick={onCancel} className="hover:text-primary">
          取消
        </button>
      </span>
      <span className="h-px flex-1 bg-border" />
    </li>
  )
}
