import { useEffect, useRef, useState } from 'react'

/** 表情回应: the emoji that can go on a message (nest.core.reactions.EMOJIS: every platform shows them). */
export const REACTION_EMOJIS = ['👍', '❤️', '🤣', '🥰', '😱', '😢', '🎉', '🔥', '👀', '🙏', '👌', '🤔', '😭', '👏', '💯', '🤗']
/** Who you are in the desk chat (nest.core.desk.DESK_PEER): your 表情回应 carry this id. */
export const YOU = 'desk'
const HOLD_MS = 450 // a press this long on a bubble (on a phone) opens the picker

/** A long press (on a touch screen) on a bubble: what opens the picker on a phone. */
export function useLongPress(onPress: (() => void) | null) {
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const fired = useRef(0) // when the last long press opened the picker
  const [pressed, setPressed] = useState(false)
  const cancel = () => {
    if (timer.current) clearTimeout(timer.current)
    timer.current = null
  }
  useEffect(() => cancel, [])
  if (!onPress) return { pressed: false, handlers: {} }
  return {
    pressed,
    handlers: {
      onTouchStart: () => {
        cancel()
        timer.current = setTimeout(() => {
          timer.current = null
          fired.current = Date.now()
          setPressed(true)
          setTimeout(() => setPressed(false), 150)
          navigator.vibrate?.(10)
          onPress()
        }, HOLD_MS)
      },
      onTouchMove: cancel,
      onTouchEnd: cancel,
      onTouchCancel: cancel,
      // The phone's own menu (copy, select) would open over the picker: not right after a long press.
      onContextMenu: (e: { preventDefault: () => void }) => {
        if (Date.now() - fired.current < 1000) e.preventDefault()
      },
    },
  }
}
