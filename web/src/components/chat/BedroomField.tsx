import { useEffect, useState } from 'react'

import { BEDROOM_KEY, planOf } from '@/lib/dorm'
import { presetsFor } from '@/lib/dorm-presets'
import { cn } from '@/lib/utils'

/** 「她的卧室」 for a new companion: her own room in the 3D 小窝 as it comes, or furnished as one of the presets. */

const ROOM = `${BEDROOM_KEY}new`
const PRESETS = presetsFor(ROOM)

export function BedroomField({ value, onChange }: { value: string; onChange: (id: string) => void }) {
  const [pictures, setPictures] = useState<string[] | null>(null)
  useEffect(() => {
    let gone = false
    // The 3D part is loaded only now, and the pictures drawn once.
    void import('@/lib/dorm-scene')
      .then(({ roomPictures }) => roomPictures([planOf(ROOM), ...PRESETS.map((p) => planOf(ROOM, p))]))
      .then((made) => !gone && setPictures(made))
      .catch(() => !gone && setPictures([]))
    return () => {
      gone = true
    }
  }, [])
  const choices = [{ id: '', name: '默认' }, ...PRESETS]
  return (
    <div className="space-y-1">
      <p className="text-sm font-medium">她的卧室</p>
      <p className="text-xs text-muted-foreground">小窝里她自己的房间先布置成哪一套；之后在小窝的「布置」里还能随便改。</p>
      <div role="radiogroup" aria-label="她的卧室" className="flex gap-2 overflow-x-auto pb-1">
        {choices.map((choice, n) => (
          <button
            key={choice.id}
            type="button"
            role="radio"
            aria-checked={value === choice.id}
            onClick={() => onChange(choice.id)}
            className={cn(
              'flex w-29 shrink-0 flex-col items-center gap-0.5 rounded-xl border px-1 pt-1 pb-1.5 text-[11px] hover:border-primary/40 hover:text-primary',
              value === choice.id && 'border-primary bg-primary/10 text-primary',
            )}
          >
            {pictures?.[n] ? (
              <img src={pictures[n]} alt="" className="h-18 w-27 rounded-lg object-cover" />
            ) : (
              <span className={cn('h-18 w-27 rounded-lg bg-muted', !pictures && 'animate-pulse')} />
            )}
            {choice.name}
          </button>
        ))}
      </div>
    </div>
  )
}
