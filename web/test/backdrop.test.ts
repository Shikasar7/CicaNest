import assert from 'node:assert/strict'
import { test } from 'node:test'

import { aspectOf, clampCrop, cutOf, frameOf, MAX_WIDTH, MAX_ZOOM, placed, STYLES, zoomAt } from '../src/lib/backdrop.ts'

const frame = { w: 400, h: 250 }
const wide = { w: 4000, h: 2000 } // twice as wide as high: the frame (1.6) is covered by its height

test('a picture just covers the frame, and can never be moved or zoomed out to show its edge', () => {
  const at = placed(wide, frame, { zoom: 1, x: 0, y: 0 })
  assert.deepEqual(at, { width: 500, height: 250, left: -50, top: 0 })
  assert.deepEqual(clampCrop({ zoom: 1, x: 90, y: 30 }, wide, frame), { zoom: 1, x: 50, y: 0 })
  assert.deepEqual(clampCrop({ zoom: 0.5, x: 0, y: 0 }, wide, frame).zoom, 1)
  assert.equal(clampCrop({ zoom: 99, x: 0, y: 0 }, wide, frame).zoom, MAX_ZOOM)
})

test('zooming in on a point keeps that point where it was', () => {
  const crop = zoomAt({ zoom: 1, x: 0, y: 0 }, wide, frame, 2, 100, 50)
  assert.equal(crop.zoom, 2)
  // The point 100 px right and 50 px down of the centre showed the same part of the picture before and after.
  const before = placed(wide, frame, { zoom: 1, x: 0, y: 0 })
  const after = placed(wide, frame, crop)
  const partOf = (at: typeof before) => [(frame.w / 2 + 100 - at.left) / at.width, (frame.h / 2 + 50 - at.top) / at.height]
  const [a, b] = [partOf(before), partOf(after)]
  assert.ok(Math.abs(a[0] - b[0]) < 1e-9 && Math.abs(a[1] - b[1]) < 1e-9)
})

test('what is cut out is what the frame shows, uploaded no wider than it is (and never past MAX_WIDTH)', () => {
  const { source, out } = cutOf(wide, frame, { zoom: 2, x: -100, y: 0 })
  // Covered at 1/8 (by its height); at zoom 2, 1/4: the frame shows 1600 × 1000 of it, moved 100 frame px
  // (400 of its own) to the right of the middle.
  assert.deepEqual(source, { x: 2000 + 400 - 800, y: 1000 - 500, w: 1600, h: 1000 })
  assert.deepEqual(out, { w: 1600, h: 1000 })
  const big = { w: 9000, h: 6000 }
  assert.equal(cutOf(big, frame, { zoom: 1, x: 0, y: 0 }).out.w, MAX_WIDTH)
  assert.equal(cutOf(big, frame, { zoom: 1, x: 0, y: 0 }).out.h, 1500)
})

test('the frame takes the chat’s shape, within reason', () => {
  assert.equal(aspectOf(1300, 900), 1300 / 900)
  assert.equal(aspectOf(5000, 100), 2.4)
  assert.equal(aspectOf(300, 2000), 0.45)
  assert.equal(aspectOf(0, 0), 1.6)
  assert.deepEqual(frameOf(1.6, 400), { w: 400, h: 250 })
  assert.deepEqual(frameOf(0.5, 400), { w: 140, h: 280 }) // a phone: as tall as it may be
})

test('styles are told apart', () => {
  assert.equal(new Set(STYLES.map((s) => s.id)).size, STYLES.length)
  assert.equal(STYLES[0].id, 'dots') // the default comes first
})
