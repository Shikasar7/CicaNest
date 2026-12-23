import { ApiError, type Message } from './api.ts'
import { applyChange, caughtUp, compareMessages, type Change } from './catch-up.ts'

type TimeKey = Pick<Message, 'id' | 'sent_at'>
type Read = (limit: number, before?: number) => Promise<Message[]>
export type Page = { rows: Message[]; more: boolean }
export type Receipt = { message_id: string; channel_id: number }
export type Sending = { key: number; externalId?: string }

// A read that failed is tried again after these waits.
const RETRY_MS = [2_000, 5_000, 15_000]

// POST returns the external id shared by all copies of the message. The echo
// may already be in the conversation, or it might arrive in a later snapshot.
export function reconcile<T extends Sending>(items: T[], rows: Message[], ack?: { key: number; id: string }): T[] {
  if (!items.length) return items
  const sent = ack ? items.map((p) => (p.key === ack.key ? { ...p, externalId: ack.id } : p)) : items
  return sent.filter((p) => !p.externalId || !rows.some((m) => m.external_id === p.externalId))
}

/** One mounted channel. Each read owns a distinct buffer: replacing it invalidates
 * even an older request that resolves after a second reconnect. */
export class ConversationFeed {
  readonly channel: number
  rows: Message[] | null
  more: boolean
  private buffer?: Change[]
  private closed = false
  private loading?: Promise<Message[] | undefined>
  private stopRetry?: () => void

  constructor(channel: number, cached?: Page) {
    this.channel = channel
    this.rows = cached?.rows ?? null
    this.more = cached?.more ?? true
  }

  dispose() {
    this.closed = true
    this.buffer = undefined
    this.stopRetry?.()
  }

  receive(change: Change): boolean {
    const channel = change.kind === 'reaction' ? change.channelId : change.message.channel_id
    if (this.closed || channel !== this.channel) return false
    this.buffer?.push(change)
    const next = applyChange(this.rows ?? [], change, this.more)
    if (next === this.rows || (!this.rows && !next.length)) return false
    this.rows = next
    return true
  }

  refresh(read: Read) {
    this.loading = this.fetchPages(read, true)
    return this.loading
  }

  /** `refresh`, tried again a few times. `failed` hears of every failure, the last one is thrown too.
   * Undefined when the chat was left or a newer `catchUp` took over: that one tells how it went. */
  async catchUp(read: Read, failed: (error: Error) => void): Promise<Message[] | undefined> {
    this.stopRetry?.()
    let stopped = this.closed
    let wake = () => {}
    this.stopRetry = () => {
      stopped = true
      wake()
    }
    for (let tries = 0; !stopped; tries++) {
      try {
        return await this.refresh(read)
      } catch (error) {
        if (stopped) return
        failed(error as Error)
        if (tries === RETRY_MS.length) throw error
      }
      await new Promise<void>((resolve) => {
        const timer = setTimeout(resolve, RETRY_MS[tries])
        wake = () => {
          clearTimeout(timer)
          resolve()
        }
      })
    }
  }

  /** Further back: one page, or as far as `target`. The row it goes on from may have been cleaned up
   * since (409): then `reread` reads the chat again, and it goes on from what is there now. */
  async history(read: Read, target?: TimeKey, reread?: () => Promise<unknown>) {
    try {
      return await this.older(read, target)
    } catch (error) {
      if (!reread || !(error instanceof ApiError && error.status === 409)) throw error
      await reread()
      return this.older(read, target)
    }
  }

  private async older(read: Read, target?: TimeKey) {
    // Never issue an older-page request from a provisional cursor.
    if (this.buffer) await this.loading
    if (this.closed || this.buffer || !this.rows?.length) return
    if (!this.more || (target && compareMessages(this.rows[0], target) <= 0)) return this.rows
    this.loading = this.fetchPages(read, false, target)
    return this.loading
  }

  private async fetchPages(read: Read, refresh: boolean, target?: TimeKey) {
    if (this.closed) return
    const changes: Change[] = []
    this.buffer = changes
    const base = this.rows
    const limit = refresh || target ? 200 : 100
    const boundary = refresh ? base?.[0] : target
    let cursor = refresh ? undefined : base?.[0]
    const pages: Message[][] = []
    try {
      // Read backwards to the previous window, not merely the latest 200.
      // Do not commit a disconnected tail if an intermediate page fails.
      let more: boolean
      do {
        const page = await read(limit, cursor?.id)
        if (this.buffer !== changes) return
        if (cursor && page.length && compareMessages(page[0], cursor) >= 0) {
          throw new Error('聊天记录已变化，请刷新后重试')
        }
        pages.push(page)
        more = page.length === limit
        cursor = page[0]
      } while (more && (boundary ? compareMessages(cursor, boundary) > 0 : refresh && base?.length === 0))

      // A one-message gap can pull in an extra 199 old rows. Do not keep
      // growing the cached window backwards on every reconnect.
      const fetched = pages.reverse().flat()
      const trim = refresh && this.more && boundary && pages.length > 1
      const snapshot = trim ? fetched.filter((m) => compareMessages(m, boundary) >= 0) : fetched
      more ||= snapshot.length < fetched.length
      this.rows = refresh
        ? caughtUp(null, snapshot, changes, more) ?? []
        : caughtUp(snapshot, base ?? [], changes, more) ?? []
      this.more = more
      return this.rows
    } catch (error) {
      if (this.buffer === changes) throw error
    } finally {
      if (this.buffer === changes) this.buffer = undefined
    }
  }
}
