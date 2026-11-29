import { useEffect, useRef, useState } from 'react'

import type { Message } from '@/lib/api'
import type { DeskGroup } from '@/lib/groups'
import type { LifeView } from '@/lib/life'
import { useSubscribe } from '@/lib/live'
import { DOT, HOME, botKey, changeUnread, groupKey, heard, read, unreadLabel } from '@/lib/unread'
import { cn } from '@/lib/utils'

/** The little coral badge on an avatar or an icon: how many, or a dot. Nothing when nothing is new.
 * A chat on 免打扰 (`muted`) shows it in grey: there if you look, not calling you. */
export function UnreadBadge({ count, muted = false, className }: { count: number; muted?: boolean; className?: string }) {
  if (!count) return null
  const dot = count === DOT
  return (
    <span
      role="status"
      aria-label={unreadLabel(count)}
      title={unreadLabel(count)}
      className={cn(
        'pointer-events-none absolute z-10 grid place-items-center rounded-full font-semibold shadow-sm ring-2 ring-card',
        muted ? 'bg-muted-foreground/55 text-card' : 'bg-[#ef5f55] text-white',
        'animate-in fade-in zoom-in-50 duration-300 ease-out motion-reduce:animate-none',
        dot ? '-top-0.5 -right-0.5 size-3' : '-top-1 -right-1.5 h-[18px] min-w-[18px] px-1 text-[10px] leading-none tabular-nums',
        className,
      )}
    >
      {dot ? '' : count > 99 ? '99+' : count}
    </span>
  )
}

const selfId = (botId: string) => botId.slice(botId.indexOf(':') + 1)
const nowSec = () => Math.floor(Date.now() / 1000)
/** You can see this page: shown and in front (not only open in a tab behind another). */
const attentiveNow = () => document.visibilityState === 'visible' && document.hasFocus()

function useAttentive() {
  const [attentive, setAttentive] = useState(attentiveNow)
  useEffect(() => {
    const update = () => setAttentive(attentiveNow())
    window.addEventListener('focus', update)
    window.addEventListener('blur', update)
    document.addEventListener('visibilitychange', update)
    return () => {
      window.removeEventListener('focus', update)
      window.removeEventListener('blur', update)
      document.removeEventListener('visibilitychange', update)
    }
  }, [])
  return attentive
}

type Place = { key: string; members: ReadonlySet<string> | null }

/** Counts what comes where you are not looking (`looking`: the key of the chat, group or 小窝 on screen, null for
 * the list). `latests`: key -> when her newest words there were said (unix seconds), so looking there clears
 * even a dot. */
export function useUnreadCounting({
  bots,
  groups,
  life,
  looking,
  latests,
}: {
  bots: readonly { bot_id: string; channel_id: number | null }[] | null
  groups: readonly DeskGroup[] | null
  life: LifeView | null
  looking: string | null
  latests: ReadonlyMap<string, number>
}) {
  const subscribe = useSubscribe()
  const attentive = useAttentive()
  const places = useRef(new Map<number, Place>())
  useEffect(() => {
    const map = new Map<number, Place>()
    for (const bot of bots ?? []) if (bot.channel_id !== null) map.set(bot.channel_id, { key: botKey(bot.bot_id), members: null })
    for (const group of groups ?? []) {
      if (group.view !== null) map.set(group.view, { key: groupKey(group.id), members: new Set(group.members.map((m) => selfId(m.bot_id))) })
    }
    places.current = map
  }, [bots, groups])

  const lookingNow = useRef(looking)
  useEffect(() => {
    lookingNow.current = looking
  }, [looking])

  // Looking there (again): all of it is read.
  const latest = looking ? (latests.get(looking) ?? 0) : 0
  useEffect(() => {
    if (looking && attentive) changeUnread((s) => read(s, looking, Math.max(nowSec(), latest)))
  }, [looking, attentive, latest])

  useEffect(
    () =>
      subscribe((item) => {
        if (item.kind !== 'message') return
        const m: Message = item.message
        const place = places.current.get(m.channel_id)
        if (!place || m.recalled_at) return
        const theirs = m.from_self || Boolean(place.members?.has(m.sender_id))
        // Yours (said here, or on her platform): you have seen that chat, then.
        if (!theirs || (lookingNow.current === place.key && attentiveNow())) {
          changeUnread((s) => read(s, place.key, Math.max(nowSec(), m.sent_at)))
        } else {
          changeUnread((s) => heard(s, place.key, m.id))
        }
      }),
    [subscribe],
  )

  // The 小窝: a little thing she told you (it goes into tomorrow's day there), or a 认识 100 天 today.
  useEffect(() => {
    if (!life?.on) return
    if (looking === HOME && attentiveNow()) return
    const today = new Date()
    today.setHours(0, 0, 0, 0)
    const dayStart = Math.floor(today.getTime() / 1000)
    const markedDay = -Number(life.day.replaceAll('-', '')) || -1 // one per day, apart from the moments' ids
    changeUnread((s) => {
      const since = s.readAt[HOME] ?? s.since
      let next = s
      for (const moment of life.moments) if (moment.at > since) next = heard(next, HOME, moment.id)
      if (since < dayStart && life.people.some((p) => p.milestone)) next = heard(next, HOME, markedDay)
      return next
    })
  }, [life, looking])
}
