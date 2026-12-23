import assert from 'node:assert/strict'
import { test } from 'node:test'

import type { Message } from '../src/lib/api.ts'
import { beforeBoundary, beforeTopic, caughtUp, insertMessage } from '../src/lib/catch-up.ts'

const m = (id: number, text = `#${id}`) => ({ id, text, sent_at: id }) as unknown as Message

test('after a break the newest are read again: missed ones come in, older history stays', () => {
  const before = [m(1), m(2), m(5), m(6)] // 3 was read further back earlier; 7 and 8 came while away
  const fresh = [m(5), m(6, 'edited'), m(7), m(8)]
  assert.deepEqual(
    caughtUp(before, fresh)?.map((x) => [x.id, x.text]),
    [[1, '#1'], [2, '#2'], [5, '#5'], [6, 'edited'], [7, '#7'], [8, '#8']],
  )
})

test('nothing read yet, or nothing fresh', () => {
  assert.deepEqual(caughtUp(null, [m(4)])?.map((x) => x.id), [4])
  const before = [m(1)]
  assert.equal(caughtUp(before, []), before)
  assert.equal(caughtUp(null, []), null)
})

test('a high-id backfill before the fresh page stays in the chat, including equal timestamps', () => {
  const earlier = { ...m(9), sent_at: 1.5 }
  const same = { ...m(3), sent_at: 2 }
  const current = [m(1), earlier, m(2), same]
  assert.deepEqual(caughtUp(current, [same, m(4)])?.map((x) => x.id), [1, 9, 2, 3, 4])
})

test('late arrivals, search and context boundaries use the same time key', () => {
  const late = { ...m(9), sent_at: 1.5 }
  assert.deepEqual(insertMessage([m(1), m(2)], late), [m(1), late, m(2)])
  assert.equal(beforeBoundary(late, 2, 2), true)
  assert.equal(beforeBoundary(late, 2, null), false)
  assert.equal(beforeBoundary(m(2), 3, 2), true)
  assert.equal(beforeBoundary(m(2), 2, 2), false)
})

test('a new topic keeps live lines stamped early by another clock, not fetched history', () => {
  const live = { ...m(9), sent_at: 1.5, source: 'live' } as Message
  const fetched = { ...m(10), sent_at: 1.5, source: 'backfill' } as Message
  const older = { ...m(1), source: 'live' } as Message
  assert.equal(beforeTopic(live, 2, 2), false)
  assert.equal(beforeTopic(fetched, 2, 2), true)
  assert.equal(beforeTopic(older, 2, 2), true)
  assert.equal(beforeTopic(fetched, 2, null), false) // a legacy boundary goes by storage order alone
  // The context window still goes by time alone.
  assert.equal(beforeBoundary(live, 2, 2), true)
})

test('backfill before a partial page does not skip the intervening history', () => {
  const page = [m(10), m(11)]
  assert.equal(insertMessage(page, m(1), true), page)
  assert.deepEqual(insertMessage(page, m(1), false), [m(1), ...page])
})
