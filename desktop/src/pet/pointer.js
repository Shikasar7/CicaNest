'use strict'

// Where the mouse is, for the 桌宠 overlay. The overlay lets the mouse through without hearing of its moves: a
// window that is told of moves it lets through sets the cursor too, and over nest's other windows (they share its
// thread) Windows then shows the cursor flickering between its arrow and theirs (the I-beam over text). So the
// page asks where the mouse is about 30 times a second, and hears of the moves only while the mouse is on a pet
// (the window takes the mouse then). A mouse that has not moved for long holds no one out.

;(function (root) {
  const ASK_MS = 33 // not heard of for this long: ask where it is
  const REST_MS = 15_000 // unmoved for this long: not looking at her any more

  class Pointer {
    constructor() {
      this.x = -1 // page pixels; -1: not over the overlay
      this.y = -1
      this.movedAt = 0
      this.heardAt = 0
    }

    get here() {
      return this.x >= 0
    }

    /** The mouse is at (x, y), or (-1, -1) elsewhere: whether that is another place than before. */
    at(x, y, t) {
      const moved = Math.abs(x - this.x) > 1 || Math.abs(y - this.y) > 1
      this.x = x
      this.y = y
      this.heardAt = t
      if (moved) this.movedAt = t
      return moved
    }

    /** Time to ask where the mouse is (at most once in ASK_MS; not while a move was just heard). */
    shouldAsk(t) {
      if (t - this.heardAt < ASK_MS) return false
      this.heardAt = t
      return true
    }

    resting(t) {
      return t - this.movedAt > REST_MS
    }
  }

  const api = { Pointer, ASK_MS, REST_MS }
  if (typeof module === 'object' && module.exports) module.exports = api
  else root.petPointer = api
})(typeof window !== 'undefined' ? window : globalThis)
