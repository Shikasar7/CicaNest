import assert from 'node:assert/strict'
import { test } from 'node:test'

import { cleanPieces, FURNITURE, MAX_PIECES, placesOf, planOf, SHARED_ROOMS } from '../src/lib/dorm.ts'
import { cleanLook, MAX_HUNG } from '../src/lib/dorm-look.ts'
import { furnishingOf, isAs, PRESETS, presetOf, presetsFor, roomKindOf } from '../src/lib/dorm-presets.ts'

const keyOf = (room: string) => (room === '卧室' ? '卧室:bot' : room)

test('every preset fits its room as it is: all of its furniture stands, all of it hangs, every use is reached', () => {
  for (const preset of PRESETS) {
    const room = planOf(keyOf(preset.room))
    assert.ok(preset.pieces.length <= MAX_PIECES && preset.look.hung.length <= MAX_HUNG, preset.name)
    assert.deepEqual(cleanPieces(room, preset.pieces), preset.pieces, preset.name)
    assert.deepEqual(cleanLook(room, preset.look, room.look), preset.look, preset.name)
    const furnished = planOf(keyOf(preset.room), preset)
    assert.ok(isAs(furnished, preset), preset.name)
    const places = placesOf(furnished)
    const uses = preset.pieces.flatMap((piece) => (FURNITURE[piece.kind] as { uses?: unknown[] }).uses ?? [])
    assert.equal(places.filter((place) => place.piece >= 0).length, uses.length, `${preset.name}: every use reached`)
    assert.ok(places.filter((place) => place.piece < 0).length >= 3, `${preset.name}: room to stand about`)
  }
})

test('presets are told apart and found by the room they are for', () => {
  assert.equal(new Set(PRESETS.map((preset) => preset.id)).size, PRESETS.length)
  assert.equal(new Set(PRESETS.map((preset) => preset.name)).size, PRESETS.length)
  for (const room of [...SHARED_ROOMS, '卧室']) assert.ok(presetsFor(keyOf(room)).length >= 2, room)
  assert.equal(roomKindOf('卧室:desk:c0001'), '卧室')
  assert.ok(presetsFor('卧室:desk:c0001').every((preset) => preset.room === '卧室'))
  assert.ok(presetsFor('阳台').every((preset) => preset.room === '阳台'))
  assert.equal(presetOf('bed-books')?.name, '书香卧室')
  assert.equal(presetOf('nothing'), undefined)
  // What a new companion's bedroom is sent as.
  assert.deepEqual(Object.keys(furnishingOf('bed-books')!), ['pieces', 'look'])
  assert.equal(furnishingOf(''), null)
})

test('a room as it comes is none of the presets', () => {
  for (const room of [...SHARED_ROOMS, '卧室:bot']) {
    const plan = planOf(room)
    assert.ok(presetsFor(room).every((preset) => !isAs(plan, preset)), room)
  }
})
