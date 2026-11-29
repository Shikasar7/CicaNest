'use strict'

const test = require('node:test')
const assert = require('node:assert/strict')

const { Unread } = require('../src/unread')

test('her words in the chat app count while you are not looking, once each', () => {
  let looking = false
  const seen = []
  const unread = new Unread({ watching: () => looking, onChange: (n) => seen.push(n) })
  unread.heard({ from_self: true, external_id: 'app:abc' })
  unread.heard({ from_self: true, external_id: 'app:abc' }) // a 桌面群 copy of the same message
  unread.heard({ from_self: false, external_id: 'app:mine' }) // what you said
  unread.heard({ from_self: true, external_id: '12345' }) // said on QQ, not in the app
  unread.heard({ from_self: true, external_id: 'app:o:def' }) // 主动找你
  assert.equal(unread.count, 2)
  assert.deepEqual(seen, [1, 2])

  looking = true
  unread.heard({ from_self: true, external_id: 'app:ghi' })
  assert.equal(unread.count, 2)
  unread.clear()
  unread.clear()
  assert.deepEqual(seen, [1, 2, 0])
})

test('the tray blinks between the coral dot and its own icon while words wait, never over 后台没有运行', () => {
  const { trayKind } = require('../src/unread')
  assert.equal(trayKind('ok', 0, true), 'ok')
  assert.equal(trayKind('ok', 2, true), 'message')
  assert.equal(trayKind('ok', 2, false), 'ok')
  assert.equal(trayKind('attention', 1, true), 'message')
  assert.equal(trayKind('attention', 1, false), 'attention')
  assert.equal(trayKind('down', 3, true), 'down')
})

test('a blink ticks on and off until it is stopped, and ends unlit', () => {
  const { Blink } = require('../src/unread')
  let tick = null
  let cleared = 0
  const timers = { setInterval: (fn) => ((tick = fn), 7), clearInterval: (id) => id === 7 && (cleared += 1) }
  const lit = []
  const blink = new Blink({ onTick: (on) => lit.push(on), timers })
  blink.set(true)
  blink.set(true) // already blinking: not a second timer
  tick()
  tick()
  assert.deepEqual(lit, [true, false, true])
  assert.equal(blink.lit, true)
  blink.set(false)
  blink.set(false)
  assert.equal(cleared, 1)
  assert.equal(blink.lit, false)
  assert.deepEqual(lit, [true, false, true, false])
})

test('more words flash the chat window behind others; reading them stops it; the Dock counts', () => {
  const { remind } = require('../src/unread')
  const flashes = []
  const badges = []
  const chat = (visible, focused) => ({ isVisible: () => visible, isFocused: () => focused, flashFrame: (on) => flashes.push(on) })
  const dock = { setBadge: (text) => badges.push(text) }
  remind({ count: 1, before: 0, chat: chat(true, false), dock })
  remind({ count: 1, before: 1, chat: chat(true, false), dock }) // the same count again: no new flash
  remind({ count: 2, before: 1, chat: chat(false, false) }) // closed to the tray: the tray is enough
  remind({ count: 3, before: 2, chat: chat(true, true) }) // in front: nothing to flash
  remind({ count: 120, before: 3, chat: null, dock })
  remind({ count: 0, before: 120, chat: chat(true, true), dock })
  assert.deepEqual(flashes, [true, false])
  assert.deepEqual(badges, ['1', '1', '99+', ''])
})

test('words in a chat on 免打扰 come without being counted', () => {
  const seen = []
  const unread = new Unread({ watching: () => false, onChange: (n) => seen.push(n), muted: (channel) => channel === 7 })
  unread.heard({ from_self: true, external_id: 'app:a', channel_id: 7 })
  unread.heard({ from_self: true, external_id: 'app:b', channel_id: 8 })
  assert.equal(unread.count, 1)
  assert.deepEqual(seen, [1])
})
