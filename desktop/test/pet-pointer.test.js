'use strict'

const test = require('node:test')
const assert = require('node:assert/strict')

const { Pointer, ASK_MS, REST_MS } = require('../src/pet/pointer')

test('where the mouse is is asked for about 30 times a second, also while it is elsewhere', () => {
  const pointer = new Pointer()
  assert.ok(ASK_MS <= 50)
  assert.equal(pointer.shouldAsk(99_999), true) // not over the overlay: asked all the same (no moves are heard)
  pointer.at(10, 20, 100_000) // a move heard (the mouse on a pet): no need to ask
  assert.equal(pointer.shouldAsk(100_000 + ASK_MS - 1), false)
  assert.equal(pointer.shouldAsk(100_000 + ASK_MS), true)
  assert.equal(pointer.shouldAsk(100_000 + ASK_MS + 1), false)
  assert.equal(pointer.shouldAsk(100_000 + ASK_MS * 2), true)
  pointer.at(-1, -1, 103_000)
  assert.equal(pointer.shouldAsk(103_000 + ASK_MS), true)
})

test('a mouse that does not move rests; the same place told again is no move', () => {
  const pointer = new Pointer()
  assert.equal(pointer.at(10, 20, 1000), true)
  assert.equal(pointer.at(10, 21, 5000), false)
  assert.equal(pointer.resting(1000 + REST_MS), false)
  assert.equal(pointer.resting(1001 + REST_MS), true)
  assert.equal(pointer.at(30, 20, 30_000), true)
  assert.equal(pointer.resting(30_001), false)
})
