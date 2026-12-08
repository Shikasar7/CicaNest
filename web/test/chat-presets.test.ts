import assert from 'node:assert/strict'
import test from 'node:test'

import type { PresetItem } from '../src/lib/api.ts'
import { changed, moved, newItem, placeLabel, sameItems, summary } from '../src/lib/chat-presets.ts'

const item = (identifier: string, more: Partial<PresetItem> = {}): PresetItem => ({
  identifier,
  name: identifier,
  role: 'system',
  content: '',
  enabled: true,
  marker: false,
  position: 'list',
  depth: 4,
  order: 100,
  triggers: [],
  ...more,
})

test('items move up and down within the list', () => {
  const list = ['甲', '乙', '丙']
  assert.deepEqual(moved(list, 2, 0), ['丙', '甲', '乙'])
  assert.deepEqual(moved(list, 0, 1), ['乙', '甲', '丙'])
  assert.deepEqual(moved(list, 0, 9), ['乙', '丙', '甲'])
  assert.equal(moved(list, 0, -1), list) // already first: nothing moves
})

test('where an item goes, in words', () => {
  assert.match(placeLabel(item('chatHistory', { marker: true })), /聊天记录/)
  assert.match(placeLabel(item('scenario', { marker: true })), /留空/)
  assert.equal(placeLabel(item('a', { position: 'chat', depth: 2 })), '插在聊天记录里，倒数第 2 条之前')
  assert.equal(placeLabel(item('a', { position: 'chat', depth: 0 })), '插在聊天记录最后')
  assert.match(placeLabel(item('a', { triggers: ['continue'] })), /不会发/)
  assert.equal(placeLabel(item('a')), '按列表顺序')
})

test('switching, counting and adding', () => {
  const list = [item('a', { content: '一二三' }), item('b', { content: '四五', enabled: false })]
  const switched = changed(list, 1, { enabled: true })
  assert.equal(list[1].enabled, false) // the old list is kept as it was
  assert.deepEqual(summary(list), { on: 1, total: 2, chars: 3 })
  assert.deepEqual(summary(switched), { on: 2, total: 2, chars: 5 })
  assert.ok(!sameItems(list, switched) && sameItems(list, [...list]))
  const added = newItem([item('custom-2'), item('b')])
  assert.equal(added.identifier, 'custom-3')
})
