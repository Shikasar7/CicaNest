import assert from 'node:assert/strict'
import { test } from 'node:test'

import type { Message } from '../src/lib/api.ts'
import { caughtUp } from '../src/lib/catch-up.ts'

const m = (id: number, text = `#${id}`) => ({ id, text }) as unknown as Message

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
