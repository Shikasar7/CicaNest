import assert from 'node:assert/strict'
import { test } from 'node:test'

import { ApiError, type Message, type Reaction } from '../src/lib/api.ts'
import { ConversationFeed, reconcile } from '../src/lib/conversation-feed.ts'

const row = (id: number, channel_id = 1) =>
  ({ id, channel_id, sent_at: id, external_id: 'app:' + id, text: 'same' }) as Message
const reaction = [{ emoji: '⭐', count: 1 }] as Reaction[]
const page = (n: number) => Array.from({ length: n }, (_, i) => row(i + 1))
const ids = (rows: Message[]) => rows.map((m) => m.id)
const settle = () => new Promise((resolve) => setImmediate(resolve))

test('first load: replay only this channel; duplicate echoes do not undo edits or recalls', async () => {
  const feed = new ConversationFeed(1)
  const read = feed.refresh(async () => [row(1), row(2)])
  feed.receive({ kind: 'message', message: row(4, 2) })
  feed.receive({ kind: 'message', message: row(3) })
  feed.receive({ kind: 'reaction', channelId: 1, messageId: 2, reactions: reaction })
  feed.receive({ kind: 'edited', message: { ...row(2), text: 'new' } })
  feed.receive({ kind: 'recall', message: { ...row(1), recalled_at: 5 } })
  feed.receive({ kind: 'message', message: row(1) })
  await read
  assert.deepEqual(ids(feed.rows!), [1, 2, 3])
  assert.equal(feed.rows![0].recalled_at, 5)
  assert.equal(feed.rows![1].text, 'new')
  assert.deepEqual(feed.rows![1].reactions, reaction)
})

test('a late response cannot roll back a newer refresh or update a chat after disposal', async () => {
  const feed = new ConversationFeed(1)
  const old = Promise.withResolvers<Message[]>()
  const stale = feed.refresh(() => old.promise)
  await feed.refresh(async () => [row(3)])
  old.resolve([row(1)])
  assert.equal(await stale, undefined)
  assert.deepEqual(ids(feed.rows!), [3])
  const late = feed.refresh(async () => [row(4)])
  feed.dispose()
  assert.equal(await late, undefined)
  assert.deepEqual(ids(feed.rows!), [3])
})

test('a gap of 450 messages is paged to the loaded boundary, including equal times and a concurrent SSE', async () => {
  const feed = new ConversationFeed(1)
  await feed.refresh(async () => page(10))
  const server = page(460).map((m) => ({ ...m, sent_at: Math.max(10, Math.ceil(m.id / 3)) }))
  const requests: (number | undefined)[] = []
  const reading = feed.refresh(async (limit, before) => {
    requests.push(before)
    return server.slice(0, before === undefined ? server.length : before - 1).slice(-limit)
  })
  feed.receive({ kind: 'message', message: row(461) })
  await reading
  assert.deepEqual(requests, [undefined, 261, 61])
  assert.deepEqual(ids(feed.rows!), ids(page(461)))
  assert.equal(feed.more, false)
})

test('failure between pages keeps the original anchor for the next attempt', async () => {
  const feed = new ConversationFeed(1)
  await feed.refresh(async () => [row(1)])
  const reading = feed.refresh(async (_, before) => {
    if (before) throw new Error('offline')
    return page(401).slice(-200)
  })
  feed.receive({ kind: 'message', message: row(402) })
  await assert.rejects(reading, /offline/)
  assert.deepEqual(ids(feed.rows!), [1, 402])
  await feed.refresh(async (limit, before) => page((before ?? 403) - 1).slice(-limit))
  assert.deepEqual(ids(feed.rows!), ids(page(402)))
})

test('reading further back also buffers edits of rows not yet loaded', async () => {
  const feed = new ConversationFeed(1)
  await feed.refresh(async () => page(250).slice(-200))
  const older = feed.history(async () => page(50))
  feed.receive({ kind: 'edited', message: { ...row(3), text: 'edited' } })
  await older
  assert.equal(feed.rows![2].text, 'edited')
  assert.equal(feed.more, false)
  await feed.refresh(async () => [])
  assert.deepEqual(feed.rows, [])
})

test('identical messages are reconciled by external_id, POST or SSE first', () => {
  const pending = [{ key: 1, text: 'same' }, { key: 2, text: 'same' }]
  const first = reconcile(pending, [row(1)], { key: 2, id: 'app:2' })
  assert.equal(first.length, 2)
  const second = reconcile(first, [row(1)], { key: 1, id: 'app:1' })
  assert.deepEqual(second.map((p) => p.key), [2])
  assert.deepEqual(reconcile(second, [row(2)]), [])
})

test('a small reconnect gap does not expand a partial window into unread history', async () => {
  const feed = new ConversationFeed(1)
  await feed.refresh(async () => page(600).slice(-200))
  await feed.refresh(async (limit, before) => page((before ?? 602) - 1).slice(-limit))
  assert.deepEqual(ids(feed.rows!), ids(page(601).slice(-201)))
  assert.equal(feed.more, true)
  const list = await feed.history(async (limit, before) => page(before! - 1).slice(-limit), row(125))
  assert.deepEqual(ids(list!), ids(page(601)))
  assert.equal(feed.more, true) // exactly two full pages; a further read establishes the end
})

test('an interrupted history search cannot revive rows after a reconnect', async () => {
  const feed = new ConversationFeed(1)
  await feed.refresh(async () => page(300).slice(-200))
  const slow = Promise.withResolvers<Message[]>()
  const search = feed.history(() => slow.promise, row(1))
  await feed.refresh(async () => [row(400)])
  slow.resolve(page(100))
  assert.equal(await search, undefined)
  assert.deepEqual(ids(feed.rows!), [400])
})

const offline = async (): Promise<Message[]> => {
  throw new Error('offline')
}

test('a failed read is tried again until the gap is filled; the failure is told meanwhile', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const feed = new ConversationFeed(1, { rows: [row(1)], more: false })
  let tries = 0
  const told: string[] = []
  const read = () => (++tries < 3 ? offline() : Promise.resolve(page(4)))
  const done = feed.catchUp(read, (e) => told.push(e.message))
  await settle()
  feed.receive({ kind: 'message', message: row(4) })
  assert.deepEqual([tries, told, ids(feed.rows!)], [1, ['offline'], [1, 4]])
  t.mock.timers.tick(1_999)
  await settle()
  assert.equal(tries, 1)
  t.mock.timers.tick(1)
  await settle()
  assert.equal(tries, 2)
  t.mock.timers.tick(5_000)
  assert.deepEqual(ids((await done)!), [1, 2, 3, 4])
  assert.deepEqual(told, ['offline', 'offline'])
})

test('three more tries, then the read fails for good', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const feed = new ConversationFeed(1)
  let tries = 0
  const told: string[] = []
  const done = feed.catchUp(() => (tries++, offline()), (e) => told.push(e.message))
  const failed = assert.rejects(done, /offline/)
  for (const wait of [2_000, 5_000, 15_000, 60_000]) {
    await settle()
    t.mock.timers.tick(wait)
  }
  await failed
  assert.deepEqual([tries, told.length], [4, 4])
})

test('leaving the chat, or a newer read, ends the tries of the one before', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const feed = new ConversationFeed(1)
  let old = 0
  const told: string[] = []
  const first = feed.catchUp(() => (old++, offline()), (e) => told.push(e.message))
  await settle()
  const second = feed.catchUp(() => offline(), () => {})
  assert.equal(await first, undefined)
  await settle()
  t.mock.timers.tick(2_000)
  await settle()
  feed.dispose()
  assert.equal(await second, undefined)
  t.mock.timers.tick(60_000)
  await settle()
  assert.deepEqual([old, told.length], [1, 1])
})

test('paging back from a row cleaned up since reads the chat again and goes on', async () => {
  const server = page(500).slice(150) // 1..150 are gone
  const requests: (number | undefined)[] = []
  const read = async (limit: number, before?: number) => {
    requests.push(before)
    const upto = before === undefined ? server.length : server.findIndex((m) => m.id === before)
    if (upto < 0) throw new ApiError(409, 'changed')
    return server.slice(0, upto).slice(-limit)
  }
  const feed = new ConversationFeed(1, { rows: page(500).slice(100), more: true })
  const list = await feed.history(read, undefined, () => feed.catchUp(read, assert.fail))
  assert.deepEqual(requests, [101, undefined, 301])
  assert.deepEqual(ids(list!), ids(server))
  assert.equal(feed.more, false)
})

test('a search past cleaned up rows goes on to where it was said', async () => {
  const server = page(900).filter((m) => m.id !== 701) // the oldest loaded one went, older ones did not
  const read = async (limit: number, before?: number) => {
    const upto = before === undefined ? server.length : server.findIndex((m) => m.id === before)
    if (upto < 0) throw new ApiError(409, 'changed')
    return server.slice(0, upto).slice(-limit)
  }
  const feed = new ConversationFeed(1, { rows: page(900).slice(700), more: true })
  const list = await feed.history(read, row(350), () => feed.catchUp(read, assert.fail))
  assert.ok(list!.some((m) => m.id === 350))
  assert.deepEqual(ids(list!), ids(server).slice(-list!.length))
})

test('a page that is refused twice, or fails another way, is not read over and over', async () => {
  for (const [status, times] of [[409, 1], [500, 0]]) {
    const feed = new ConversationFeed(1, { rows: [row(5)], more: true })
    let again = 0
    const refused = async (): Promise<Message[]> => {
      throw new ApiError(status, 'no')
    }
    await assert.rejects(feed.history(refused, undefined, async () => void again++), { status })
    assert.equal(again, times)
  }
})
