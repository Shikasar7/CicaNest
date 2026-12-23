import { Eye, EyeOff, LoaderCircle, Pencil, Scissors, Undo2 } from 'lucide-react'
import { Fragment, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'

import { DecisionCard } from '@/components/DecisionCard'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import {
  getJson,
  sendJson,
  type ContextView,
  type Decision,
  type Group,
  type Message,
  type MessageEdited,
  type Timeline,
} from '@/lib/api'
import { formatAgo, formatTime } from '@/lib/format'
import { useBots, useLive } from '@/lib/live'
import { beforeBoundary, beforeTopic, insertMessage } from '@/lib/catch-up'
import { isGroupUser } from '@/lib/groups'
import type { Bot } from '@/lib/api'
import { cn } from '@/lib/utils'

function groupTitle(group: Group): string {
  if (group.kind === 'group') return group.name || `群 ${group.external_id}`
  // A private chat belongs to one of our accounts: the same person may talk to each bot.
  const bot = group.channels[0]?.account_name
  return `${bot ? `${bot}的` : ''}私聊：${group.name || group.external_id}`
}

function GroupList({ groups, selected, onSelect }: {
  groups: Group[]
  selected: string | null
  onSelect: (key: string) => void
}) {
  if (groups.length === 0) {
    return <p className="p-4 text-sm text-muted-foreground">还没有收到消息。账号在线后，群里有人说话就会出现在这里。</p>
  }
  return (
    <ul className="divide-y">
      {groups.map((group) => (
        <li key={group.key}>
          <button
            type="button"
            onClick={() => onSelect(group.key)}
            className={cn('w-full px-4 py-3 text-left text-sm hover:bg-muted/60', selected === group.key && 'bg-muted')}
          >
            <div className="truncate font-medium">{groupTitle(group)}</div>
            <div className="flex justify-between gap-2 text-xs text-muted-foreground">
              <span className="truncate">{group.channels.map((c) => c.account_name).join('、')}</span>
              <span className="shrink-0">{group.last_message_at ? formatAgo(group.last_message_at) : '无消息'}</span>
            </div>
          </button>
        </li>
      ))}
    </ul>
  )
}

/** Where a message stands in what the companions read (上下文管理). */
type Standing = 'read' | 'past' | 'old'

const STANDING_NOTE: Record<Exclude<Standing, 'read'>, string> = {
  past: '新话题之前：她们不再看',
  old: '在最近的上下文之外',
}

function MessageRow({
  message,
  botNumbers,
  standing,
  onEdit,
  onTopic,
}: {
  message: Message
  botNumbers: Set<string> | null
  standing: Standing
  /** 改 or 不让她们看到: answers what went wrong, '' when it went through. */
  onEdit: (message: Message, change: { text?: string; hidden?: boolean }) => Promise<string>
  onTopic: (message: Message) => Promise<string>
}) {
  const bot = botNumbers === null ? !isGroupUser(message) : botNumbers.has(message.sender_id)
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const hidden = Boolean(message.hidden_at)
  const run = async (work: () => Promise<string>) => {
    setBusy(true)
    setError('')
    const problem = await work()
    setBusy(false)
    setError(problem)
    return problem === ''
  }
  const save = async () => {
    if (await run(() => onEdit(message, { text: draft }))) setEditing(false)
  }
  return (
    <li className={cn('group/row px-4 py-2 text-sm', bot && 'bg-primary/5', (hidden || standing !== 'read') && 'opacity-55')}>
      <div className="flex items-baseline gap-2 text-xs text-muted-foreground">
        <span className={cn('shrink-0 font-medium whitespace-nowrap text-foreground', bot && 'text-primary')}>
          {message.sender_name}
          {bot && '（bot）'}
        </span>
        <span className="shrink-0">{formatTime(message.sent_at)}</span>
        {message.source === 'backfill' && <Badge variant="outline" className="h-4 px-1 text-[10px]">断线后补收</Badge>}
        {message.recalled_at && <Badge variant="outline" className="h-4 px-1 text-[10px]">已撤回</Badge>}
        {hidden && <Badge variant="outline" className="h-4 px-1 text-[10px]">她们看不到</Badge>}
        {message.edited_at && <Badge variant="outline" className="h-4 px-1 text-[10px]">改过</Badge>}
        {!hidden && standing !== 'read' && <span className="min-w-0 truncate text-[11px]">{STANDING_NOTE[standing]}</span>}
        {!editing && (
          <span className="ml-auto flex shrink-0 gap-0.5 opacity-0 transition-opacity group-focus-within/row:opacity-100 group-hover/row:opacity-100">
            <Button
              variant="ghost"
              size="xs"
              disabled={busy}
              title="改这条消息在 nest 里的文字：她们以后看到的是改过的（已经发到平台上的不会变）"
              onClick={() => {
                setDraft(message.text)
                setEditing(true)
                setError('')
              }}
            >
              <Pencil />改
            </Button>
            <Button
              variant="ghost"
              size="xs"
              disabled={busy}
              title={hidden ? '让她们回话时又能看到这条' : '她们回话时不再看这条（记录里还留着，随时能让她们再看到）'}
              onClick={() => void run(() => onEdit(message, { hidden: !hidden }))}
            >
              {hidden ? <Eye /> : <EyeOff />}
              {hidden ? '让她们看到' : '不让她们看到'}
            </Button>
            <Button
              variant="ghost"
              size="xs"
              disabled={busy}
              title="从这条开始算新话题：之前的消息（和私聊里旧聊天的笔记）她们都不再看"
              onClick={() => void run(() => onTopic(message))}
            >
              <Scissors />从这里开新话题
            </Button>
          </span>
        )}
      </div>
      {editing ? (
        <div className="mt-1 space-y-1.5">
          <Textarea
            value={draft}
            autoFocus
            maxLength={4000}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Escape') setEditing(false)
              if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) void save()
            }}
          />
          <div className="flex items-center gap-2">
            <Button size="sm" disabled={busy || !draft.trim() || draft === message.text} onClick={() => void save()}>
              {busy && <LoaderCircle className="animate-spin" />}保存
            </Button>
            <Button size="sm" variant="ghost" disabled={busy} onClick={() => setEditing(false)}>
              取消
            </Button>
            <span className="text-xs text-muted-foreground">只改 nest 里的记录，她们下次回话时看到的是这句；平台上已经发出去的不变。</span>
          </div>
        </div>
      ) : (
        <p
          className={cn(
            'whitespace-pre-wrap break-words',
            message.recalled_at && 'text-muted-foreground line-through',
            hidden && 'text-muted-foreground',
          )}
        >
          {message.text || '（空消息）'}
        </p>
      )}
      {error && <p className="mt-1 text-xs text-destructive">{error}</p>}
    </li>
  )
}

/** A line across the timeline: where the 新话题 starts, or where their context window starts. */
function Divider({ children }: { children: React.ReactNode }) {
  return (
    <li className="flex items-center gap-3 px-4 py-2 text-xs text-muted-foreground">
      <span className="h-px flex-1 bg-border" />
      <span className="flex shrink-0 items-center gap-2">{children}</span>
      <span className="h-px flex-1 bg-border" />
    </li>
  )
}

/** A private chat's note of older talk: what she still has of what fell out of her context window. */
function NoteBox({ note, onSave }: { note: string; onSave: (note: string) => Promise<string> }) {
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const save = async (text: string) => {
    setBusy(true)
    const problem = await onSave(text)
    setBusy(false)
    setError(problem)
    if (!problem) setEditing(false)
  }
  return (
    <div className="border-b bg-muted/30 px-4 py-2 text-xs">
      <div className="flex items-center gap-2">
        <span className="font-medium text-foreground">旧聊天的笔记</span>
        <span className="text-muted-foreground">更早的私聊滑出上下文后，她靠这段记得聊过什么</span>
        {!editing && (
          <span className="ml-auto flex gap-0.5">
            <Button
              variant="ghost"
              size="xs"
              onClick={() => {
                setDraft(note)
                setEditing(true)
                setError('')
              }}
            >
              <Pencil />改
            </Button>
            {note && (
              <Button variant="ghost" size="xs" disabled={busy} title="清空后，这些旧聊天她就不记得了" onClick={() => void save('')}>
                清空
              </Button>
            )}
          </span>
        )}
      </div>
      {editing ? (
        <div className="mt-1.5 space-y-1.5">
          <Textarea value={draft} autoFocus maxLength={2000} onChange={(e) => setDraft(e.target.value)} />
          <div className="flex gap-2">
            <Button size="sm" disabled={busy || draft === note} onClick={() => void save(draft)}>
              {busy && <LoaderCircle className="animate-spin" />}保存
            </Button>
            <Button size="sm" variant="ghost" disabled={busy} onClick={() => setEditing(false)}>
              取消
            </Button>
          </div>
        </div>
      ) : (
        <p className="mt-1 line-clamp-3 whitespace-pre-wrap text-muted-foreground" title={note}>
          {note || '还没有：聊得还不够多，或者被清空了。'}
        </p>
      )}
      {error && <p className="mt-1 text-destructive">{error}</p>}
    </div>
  )
}

type Row = { at: number; key: string; message?: Message; decision?: Decision }

function GroupTimeline({ group, botNumbers }: { group: Group; botNumbers: Set<string> | null }) {
  const { subscribe } = useLive()
  const [timeline, setTimeline] = useState<Timeline | null>(null)
  const [error, setError] = useState('')
  const scroller = useRef<HTMLDivElement>(null)
  const stickToBottom = useRef(true)
  const [again, setAgain] = useState(0) // bumped when the live connection is back: read the timeline again

  useEffect(() => {
    stickToBottom.current = true
  }, [group.key])

  useEffect(() => {
    let cancelled = false
    getJson<Timeline>(`/api/groups/${encodeURIComponent(group.key)}/timeline`).then(
      (data) => !cancelled && (setTimeline(data), setError('')),
      (e: Error) => !cancelled && setError(`读取消息失败：${e.message}`),
    )
    return () => {
      cancelled = true
    }
  }, [group.key, again])

  useEffect(() => subscribe((item) => item.kind === 'reconnected' && setAgain((n) => n + 1)), [subscribe])

  useEffect(
    () =>
      subscribe((item) =>
        setTimeline((current) => {
          if (!current || item.kind === 'log' || item.kind === 'watch' || item.kind === 'task' || item.kind === 'workspace' || item.kind === 'approval' || item.kind === 'desk_delta' || item.kind === 'game' || item.kind === 'reaction' || item.kind === 'reconnected') return current
          if (item.kind === 'decision') {
            if (!current.channel_ids.includes(item.decision.channel_id)) return current
            if (current.decisions.some((d) => d.id === item.decision.id)) return current
            return { ...current, decisions: [...current.decisions, item.decision] }
          }
          // The same group message arrives once per bot account; show the viewer account's copy.
          if (item.message.channel_id !== current.viewer_channel_id) return current
          if (item.kind === 'recall' || item.kind === 'edited') {
            return { ...current, messages: current.messages.map((m) => (m.id === item.message.id ? item.message : m)) }
          }
          if (current.messages.some((m) => m.id === item.message.id)) return current
          return { ...current, messages: insertMessage(current.messages, item.message) }
        }),
      ),
    [subscribe],
  )

  const rows = useMemo<Row[]>(() => {
    if (!timeline) return []
    const items: Row[] = [
      ...timeline.messages.map((m) => ({ at: m.sent_at, key: `m${m.id}`, message: m })),
      ...timeline.decisions.map((d) => ({ at: d.created_at, key: `d${d.id}`, decision: d })),
    ]
    return items.sort((a, b) => a.at - b.at)
  }, [timeline])

  const reread = () => setAgain((n) => n + 1)
  const failed = (e: unknown) => (e as Error).message || '没改成'
  const edit = async (message: Message, change: { text?: string; hidden?: boolean }) => {
    try {
      await sendJson<MessageEdited>('PATCH', `/api/messages/${message.id}`, change)
      reread() // their context window moves when one is left out or let back in
      return ''
    } catch (e) {
      return failed(e)
    }
  }
  const context = (view: ContextView) =>
    setTimeline((current) => current && { ...current, ...view })
  const startTopic = async (message: Message | null) => {
    try {
      context(await sendJson<ContextView>('PUT', `/api/groups/${encodeURIComponent(group.key)}/topic`, { message_id: message?.id ?? null }))
      return ''
    } catch (e) {
      return failed(e)
    }
  }
  const saveNote = async (note: string) => {
    try {
      context(await sendJson<ContextView>('PUT', `/api/groups/${encodeURIComponent(group.key)}/note`, { note }))
      return ''
    } catch (e) {
      return failed(e)
    }
  }
  // Each message's place in what they read: before the 新话题, out of the window, or read.
  const standing = (message: Message): Standing => {
    if (!timeline) return 'read'
    if (timeline.topic_from !== null && beforeTopic(message, timeline.topic_from, timeline.topic_at)) return 'past'
    if (timeline.window_from === null || beforeBoundary(message, timeline.window_from, timeline.window_at)) return 'old'
    return 'read'
  }
  const first = timeline?.topic_from == null ? undefined : timeline.messages.find((m) => standing(m) !== 'past')
  const topicLine = first && timeline && (first !== timeline.messages[0] ||
    (first.id === timeline.topic_from && (timeline.topic_at == null || timeline.topic_at === first.sent_at)))
    ? first.id : null
  const [undoing, setUndoing] = useState(false)

  useLayoutEffect(() => {
    const el = scroller.current
    if (el && stickToBottom.current) el.scrollTop = el.scrollHeight
  }, [rows])

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="border-b px-4 py-3">
        <div className="font-medium">{groupTitle(group)}</div>
        <div className="text-xs text-muted-foreground">
          消息取自 {timeline?.viewer ?? '…'} 的视角 · 绿色卡片是 bot 本来会说的话（只看不说，不会真的发出去）
          · 没有卡片的消息表示没触发：没点名，也没到插话的时机
        </div>
        <div className="mt-1 text-xs text-muted-foreground">
          上下文管理：把鼠标放到一条消息上，可以改它的字、不让她们看到它，或者从它开始新话题。只改 nest
          里的记录，她们下次回话时生效；平台上已经发出去的消息不会变。
          {timeline?.topic_from != null && topicLine === null && (
            <>
              {' '}现在有个新话题，开头不在当前记录中。
              <Button variant="link" size="xs" className="h-auto px-0.5" onClick={() => void startTopic(null)}>
                取消新话题
              </Button>
            </>
          )}
        </div>
      </div>
      {group.kind === 'private' && timeline && <NoteBox note={timeline.note} onSave={saveNote} />}
      <div
        ref={scroller}
        className="min-h-0 flex-1 overflow-y-auto py-1"
        onScroll={(e) => {
          const el = e.currentTarget
          stickToBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40
        }}
      >
        {error && <p className="px-4 py-2 text-sm text-destructive">{error}</p>}
        <ul>
          {rows.map((row) =>
            row.message ? (
              <Fragment key={row.key}>
                {row.message.id === topicLine && (
                  <Divider>
                    <Scissors className="size-3" />
                    新话题从这里开始，往上的她们不再看
                    <Button
                      variant="ghost"
                      size="xs"
                      disabled={undoing}
                      onClick={async () => {
                        setUndoing(true)
                        await startTopic(null)
                        setUndoing(false)
                      }}
                    >
                      <Undo2 />取消新话题
                    </Button>
                  </Divider>
                )}
                {row.message.id === timeline?.window_from && row.message.id !== topicLine && (
                  <Divider>往下是她们回话时会看的最近消息{group.kind === 'private' ? '；往上的只剩旧聊天的笔记' : ''}</Divider>
                )}
                <MessageRow
                  message={row.message}
                  botNumbers={botNumbers}
                  standing={standing(row.message)}
                  onEdit={edit}
                  onTopic={startTopic}
                />
              </Fragment>
            ) : (
              <DecisionCard key={row.key} decision={row.decision!} />
            ),
          )}
        </ul>
      </div>
    </div>
  )
}

export function Messages() {
  const { channelsVersion } = useLive()
  const { data: bots } = useBots<Bot[]>('/api/bots')
  const [groups, setGroups] = useState<Group[]>([])
  const [selected, setSelected] = useState<string | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    const timer = setTimeout(() => {
      getJson<Group[]>('/api/groups').then(
        (rows) => {
          setGroups(rows)
          setError('')
          setSelected((current) => current ?? rows[0]?.key ?? null)
        },
        (e: Error) => setError(`读取群列表失败：${e.message}`),
      )
    }, 1000)
    return () => clearTimeout(timer)
  }, [channelsVersion])

  const group = groups.find((g) => g.key === selected) ?? null
  const botNumbers = useMemo(() => {
    if (group?.key.startsWith('desk:group:desk-g')) return null
    const platform = group?.key.split(':')[0]
    return new Set((bots ?? []).filter((b) => (b.platform ?? 'qq') === platform).map((b) => b.self_id))
  }, [group, bots])

  return (
    <div className="flex h-[calc(100svh-9rem)] min-h-96 overflow-hidden rounded-xl border bg-card">
      <aside className="w-64 shrink-0 overflow-y-auto border-r">
        {error && <p className="p-4 text-sm text-destructive">{error}</p>}
        <GroupList groups={groups} selected={selected} onSelect={setSelected} />
      </aside>
      {group ? (
        <GroupTimeline key={group.key} group={group} botNumbers={botNumbers} />
      ) : (
        <div className="flex flex-1 items-center justify-center text-sm text-muted-foreground">选一个群查看消息</div>
      )}
    </div>
  )
}
