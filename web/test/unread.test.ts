import assert from 'node:assert/strict'
import test from 'node:test'

import { DOT, HOME, botKey, fresh, groupKey, heard, read, unreadLabel, unreadOf } from '../src/lib/unread.ts'

const at = 1_800_000_000
const sanhua = botKey('qq:900000001')
const tea = groupKey(3)

test('her words count once each, chat by chat, and looking there reads them all', () => {
  let s = fresh(at)
  s = heard(s, sanhua, 11)
  s = heard(s, sanhua, 11) // the same message again (an edit, a 桌面群 copy)
  s = heard(s, sanhua, 12)
  s = heard(s, tea, 40)
  assert.equal(unreadOf(s, sanhua), 2)
  assert.equal(unreadOf(s, tea), 1)
  assert.equal(unreadOf(s, botKey('desk:ayue')), 0)

  s = read(s, sanhua, at + 60)
  assert.equal(unreadOf(s, sanhua), 0)
  assert.equal(unreadOf(s, tea), 1)
  assert.equal(heard(s, sanhua, 12), s, 'counted before: not again after reading')
})

test('words that came while no page was open show as a dot until you look', () => {
  let s = fresh(at)
  assert.equal(unreadOf(s, sanhua, at - 5), 0, 'older than this browser: not news')
  assert.equal(unreadOf(s, sanhua, at + 30), DOT)
  s = read(s, sanhua, at + 30)
  assert.equal(unreadOf(s, sanhua, at + 30), 0)
  assert.equal(unreadOf(s, sanhua, at + 90), DOT, 'something newer of hers since')
  s = heard(s, sanhua, 99)
  assert.equal(unreadOf(s, sanhua, at + 90), 1, 'a count says more than a dot')
})

test('reading twice changes nothing; the 小窝 counts like a chat', () => {
  let s = read(fresh(at), HOME, at + 10)
  assert.equal(read(s, HOME, at + 10), s)
  s = heard(s, HOME, 5)
  assert.equal(unreadOf(s, HOME), 1)
})

test('what a badge says', () => {
  assert.equal(unreadLabel(DOT), '有新消息')
  assert.equal(unreadLabel(3), '3 条新消息')
  assert.equal(unreadLabel(0), '')
})
