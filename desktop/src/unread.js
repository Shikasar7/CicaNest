'use strict'

// 托盘未读数: what the companions said in the chat app while you were not looking at the
// chat window. Counted from nest's live events in the main process, so it counts with the window closed
// too; looking at the chat window clears it.
//
// Like QQ, unread words are told three ways: the tray icon blinks (a coral dot, then the icon as it was),
// the chat window's taskbar button flashes when it is open behind others (Windows), and the Dock icon
// carries the count (macOS).

const KEEP_IDS = 500 // a 桌面群 message arrives once per member: counted once, by its id
const BLINK_MS = 500

class Unread {
  /** watching(): whether you are looking at the chat window now; onChange(count) when the count changes;
   * muted(channelId): that chat or desk group is on 免打扰 (its words come, uncounted). */
  constructor({ watching, onChange, muted = () => false }) {
    this.watching = watching
    this.onChange = onChange
    this.muted = muted
    this.count = 0
    this.ids = new Set()
  }

  /** A "message" event of nest. Her words in the chat app (ids "app:…") count; anything else does not. */
  heard(message) {
    if (!message || !message.from_self) return
    const id = String(message.external_id || '')
    if (!id.startsWith('app:') || this.ids.has(id)) return
    this.ids.add(id)
    if (this.ids.size > KEEP_IDS) this.ids.delete(this.ids.values().next().value)
    if (this.watching() || this.muted(message.channel_id)) return
    this.count += 1
    this.onChange(this.count)
  }

  clear() {
    if (this.count === 0) return
    this.count = 0
    this.onChange(0)
  }
}

/** The tray icon shown: while words wait unread it blinks between the coral dot ("message") and the icon of
 * nest's state, unless nest is down (no words can come then, and down must stay plain to see). */
function trayKind(state, unread, lit) {
  if (unread > 0 && state !== 'down' && lit) return 'message'
  return state
}

/** A tick every BLINK_MS while on: onTick(lit) with lit turning true, false, true… and false once when it stops. */
class Blink {
  constructor({ onTick, every = BLINK_MS, timers = { setInterval, clearInterval } }) {
    this.onTick = onTick
    this.every = every
    this.timers = timers
    this.timer = null
    this.lit = false
  }

  get running() {
    return this.timer !== null
  }

  set(on) {
    if (on === this.running) return
    if (on) {
      this.lit = true
      this.onTick(true)
      this.timer = this.timers.setInterval(() => {
        this.lit = !this.lit
        this.onTick(this.lit)
      }, this.every)
    } else {
      this.timers.clearInterval(this.timer)
      this.timer = null
      this.lit = false
      this.onTick(false)
    }
  }
}

/** Besides the tray, for a new count (before: the one it was).
 * chat: the chat window (BrowserWindow, alive) on Windows, else null: its taskbar button flashes when more words
 * come while it is open but not in front, and stops once they are read (Windows itself stops it on focus too).
 * dock: app.dock on macOS, else null: the icon there shows how many. */
function remind({ count, before, chat = null, dock = null }) {
  dock?.setBadge(count > 0 ? (count > 99 ? '99+' : String(count)) : '')
  if (!chat) return
  if (count === 0) chat.flashFrame(false)
  else if (count > before && chat.isVisible() && !chat.isFocused()) chat.flashFrame(true)
}

module.exports = { Unread, Blink, BLINK_MS, remind, trayKind }
