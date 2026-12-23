import { useCallback, useEffect, useEffectEvent, useRef, useState } from 'react'

import { getJson, type Message } from './api'
import type { Change } from './catch-up'
import { ConversationFeed, reconcile, type Page, type Receipt, type Sending } from './conversation-feed'
import { useSubscribe } from './live'

// Last seen in this window. Both conversation components are keyed by channel.
const seen = new Map<number, Page>()

export function useConversationFeed<T extends Sending>(channel: number | null, onReconnect: (last?: Message) => void) {
  const subscribe = useSubscribe()
  const active = useRef<ConversationFeed | null>(null)
  const [page, setPage] = useState(() => (channel === null ? undefined : seen.get(channel)))
  const [feedError, setFeedError] = useState('')
  const [pending, setPending] = useState<T[]>([])
  const serial = useRef(0)
  const reread = useRef<() => Promise<void>>(async () => {})
  const reconnected = useEffectEvent(onReconnect)

  const read = useCallback(
    (limit: number, before?: number) =>
      getJson<Message[]>(`/api/channels/${channel}/messages?limit=${limit}${before == null ? '' : '&before=' + before}`),
    [channel],
  )

  const display = useCallback((feed: ConversationFeed) => {
    if (feed !== active.current || !feed.rows) return
    const next = { rows: feed.rows, more: feed.more }
    seen.set(feed.channel, next)
    setPage(next)
    setPending((list) => reconcile(list, next.rows))
  }, [])

  const receive = useCallback(
    (change: Change) => {
      const feed = active.current
      if (feed?.receive(change)) display(feed)
    },
    [display],
  )

  useEffect(() => {
    if (channel === null) return
    const feed = new ConversationFeed(channel, seen.get(channel))
    active.current = feed
    let missed = false // a reconnect has not been made up for yet, whichever read does it
    const refresh = async () => {
      const rows = await feed.catchUp(read, (e) => setFeedError(`聊天记录没读出来，过一会儿再试试（${e.message}）`))
      if (!rows || active.current !== feed) return
      display(feed)
      setFeedError('')
      if (missed) reconnected(rows.at(-1))
      missed = false
    }
    reread.current = refresh
    const start = () => void refresh().catch(() => {}) // the page says so already
    const unsubscribe = subscribe((item) => {
      if (item.kind === 'reconnected') {
        missed = true
        start()
      } else if (item.kind === 'message' || item.kind === 'recall' || item.kind === 'edited' || item.kind === 'reaction') {
        receive(item)
      }
    })
    start()
    return () => {
      unsubscribe()
      feed.dispose()
      active.current = null
    }
  }, [channel, display, read, receive, subscribe])

  const history = async (target?: Pick<Message, 'id' | 'sent_at'>) => {
    const feed = active.current
    if (!feed) return
    const rows = await feed.history(read, target, () => reread.current())
    if (!rows || feed !== active.current) return
    display(feed)
    return rows
  }

  const acknowledge = (key: number, receipt: Receipt) => {
    const rows = active.current?.rows ?? []
    setPending((list) =>
      receipt.channel_id === channel
        ? reconcile(list, rows, { key, id: receipt.message_id })
        : list.filter((p) => p.key !== key),
    )
  }

  return {
    messages: page?.rows ?? null,
    more: page?.more ?? true,
    feedError,
    receive,
    history,
    pending,
    setPending,
    nextKey: () => ++serial.current,
    acknowledge,
  }
}
