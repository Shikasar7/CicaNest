/** 未读: what was said in a companion's chat or a 桌面群, and what happened in the 小窝, while you were not
 * looking there — the little coral badges on the chat list's avatars and on 「小窝」, like QQ's.
 *
 * Counted in the page from nest's live messages (the desktop app keeps the chat window loaded while it is
 * hidden, so it counts then too) and kept in localStorage, so the console and the chat window share one count
 * and a reload keeps it. Something that came while no page was open is noticed by the list's last message
 * being hers and newer than when you last looked: a dot then, since how many is not known.
 *
 * The desktop tray's own count (desktop/src/unread.js) is the one that blinks; this one only draws. */

import { useSyncExternalStore } from 'react'

export type UnreadState = {
  /** key -> how many came unread. Keys: 'bot:<bot id>', 'group:<id>', 'home'. */
  counts: Record<string, number>
  /** key -> the message ids counted lately (a message can arrive more than once: an edit, a group copy). */
  ids: Record<string, number[]>
  /** key -> when you last looked there (unix seconds). */
  readAt: Record<string, number>
  /** When this browser first counted (unix seconds): older things are not news. */
  since: number
}

export const botKey = (botId: string) => `bot:${botId}`
export const groupKey = (groupId: number) => `group:${groupId}`
export const HOME = 'home'
/** unreadOf's answer when something is new but how much is not known: drawn as a dot. */
export const DOT = -1

const STORE = 'nest-unread'
const KEEP_IDS = 50
const now = () => Math.floor(Date.now() / 1000)

export const fresh = (at = now()): UnreadState => ({ counts: {}, ids: {}, readAt: {}, since: at })

/** One more message (or 小窝 moment) by its id; the same id twice counts once. */
export function heard(state: UnreadState, key: string, id: number): UnreadState {
  const ids = state.ids[key] ?? []
  if (ids.includes(id)) return state
  return {
    ...state,
    counts: { ...state.counts, [key]: (state.counts[key] ?? 0) + 1 },
    ids: { ...state.ids, [key]: [...ids, id].slice(-KEEP_IDS) },
  }
}

/** You looked there at `at`: nothing unread in it any more. */
export function read(state: UnreadState, key: string, at = now()): UnreadState {
  if (!state.counts[key] && (state.readAt[key] ?? 0) >= at) return state
  const { [key]: _gone, ...counts } = state.counts
  return { ...state, counts, readAt: { ...state.readAt, [key]: at } }
}

/** What the badge shows: how many came unread; DOT when the newest thing there (`latest`, unix seconds, only
 * when it is hers) is newer than when you last looked but none was counted; 0 for nothing new. */
export function unreadOf(state: UnreadState, key: string, latest?: number | null): number {
  const count = state.counts[key] ?? 0
  if (count > 0) return count
  if (latest && latest > (state.readAt[key] ?? state.since)) return DOT
  return 0
}

/** How a badge reads to a screen reader, and on hover. */
export function unreadLabel(count: number): string {
  if (count === DOT) return '有新消息'
  return count > 0 ? `${count} 条新消息` : ''
}

// ---- the shared store (localStorage, every tab and window of this nest) ----------------------------------

let cache: UnreadState | null = null
const listeners = new Set<() => void>()

function load(): UnreadState {
  try {
    const raw = JSON.parse(localStorage.getItem(STORE) ?? 'null') as Partial<UnreadState> | null
    if (raw && typeof raw.since === 'number') {
      return { counts: raw.counts ?? {}, ids: raw.ids ?? {}, readAt: raw.readAt ?? {}, since: raw.since }
    }
  } catch {
    // unreadable: start again
  }
  const started = fresh()
  try {
    localStorage.setItem(STORE, JSON.stringify(started))
  } catch {
    // private mode: counts for this page only
  }
  return started
}

function snapshot(): UnreadState {
  cache ??= load()
  return cache
}

function subscribe(listener: () => void) {
  listeners.add(listener)
  const elsewhere = (event: StorageEvent) => {
    if (event.key !== STORE && event.key !== null) return
    cache = null
    listener()
  }
  window.addEventListener('storage', elsewhere)
  return () => {
    listeners.delete(listener)
    window.removeEventListener('storage', elsewhere)
  }
}

/** Change the count, from what is stored now (another window may have just counted the same message). */
export function changeUnread(change: (state: UnreadState) => UnreadState) {
  const before = load()
  const after = change(before)
  if (after === before) return
  cache = after
  try {
    localStorage.setItem(STORE, JSON.stringify(after))
  } catch {
    // full or private mode: this page still shows it
  }
  for (const listener of listeners) listener()
}

export function useUnread(): UnreadState {
  return useSyncExternalStore(subscribe, snapshot, snapshot)
}
