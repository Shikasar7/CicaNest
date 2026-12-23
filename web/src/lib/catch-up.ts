import type { Message } from './api.ts'
import type { LiveItem } from './live.tsx'

export type Change = Extract<LiveItem, { kind: 'message' | 'recall' | 'edited' | 'reaction' }>

type TimeKey = Pick<Message, 'sent_at' | 'id'>

export function compareMessages(a: TimeKey, b: TimeKey): number {
  return a.sent_at - b.sent_at || a.id - b.id
}

// Null time means a legacy boundary without a surviving local message.
export function beforeBoundary(m: TimeKey, id: number, at: number | null): boolean {
  return at == null ? m.id < id : compareMessages(m, { id, sent_at: at }) < 0
}

// Before the 新话题, as the server's HEARD has it: a live line stored after the boundary is new even
// when another clock stamped it early; only history fetched later goes by its time alone.
export function beforeTopic(m: TimeKey & Pick<Message, 'source'>, id: number, at: number | null): boolean {
  return beforeBoundary(m, id, at) && (m.id < id || m.source === 'backfill')
}

/** Insert a previously unseen message without moving a partial history's paging cursor
 * across an unloaded gap. Earlier backfills will appear when that page is read. */
export function insertMessage(current: Message[], message: Message, hasOlder = false): Message[] {
  if (hasOlder && current.length && compareMessages(message, current[0]) < 0) return current
  const last = current.at(-1)
  if (!last || compareMessages(last, message) < 0) return [...current, message]
  const at = current.findIndex((m) => compareMessages(m, message) >= 0)
  return [...current.slice(0, at), message, ...current.slice(at)]
}

// A "message" is an insert, not a replacement: an echoed insert may already
// have been edited or recalled in the snapshot. Edits do not carry reactions.
export function applyChange(rows: Message[], change: Change, more: boolean): Message[] {
  const id = change.kind === 'reaction' ? change.messageId : change.message.id
  const at = rows.findIndex((m) => m.id === id)
  if (change.kind === 'message') return at < 0 ? insertMessage(rows, change.message, more) : rows
  if (at < 0) return rows
  const old = rows[at]
  if (change.kind === 'reaction') return rows.with(at, { ...old, reactions: change.reactions })
  if (change.kind === 'recall') return rows.with(at, { ...old, recalled_at: change.message.recalled_at })
  const edited = change.message
  if ((old.edited_at ?? 0) > (edited.edited_at ?? 0)) return rows
  return rows.with(at, { ...edited, recalled_at: old.recalled_at ?? edited.recalled_at, reactions: old.reactions })
}

/** Replace the range covered by the snapshot, then replay only events since the request began. */
export function caughtUp(
  current: Message[] | null,
  fresh: Message[],
  changes: Change[] = [],
  more = false,
): Message[] | null {
  const snapshot = fresh.length
    ? [...(current ?? []).filter((m) => compareMessages(m, fresh[0]) < 0), ...fresh]
    : current
  if (!changes.length) return snapshot
  return changes.reduce((rows, change) => applyChange(rows, change, more), snapshot ?? [])
}
