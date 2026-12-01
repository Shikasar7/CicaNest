import { useState } from 'react'

import { PetArt } from '@/components/chat/PetArt'
import { StickerPacks } from '@/components/chat/StickerPacks'
import { cn } from '@/lib/utils'

/** 「形象」: what nest draws of her from her picture — her 表情包 and her 桌宠. */

export type LooksTab = 'stickers' | 'pet'

export function Looks({
  initialBot,
  initialTab = 'stickers',
  onClose,
}: {
  initialBot: string | null
  initialTab?: LooksTab
  /** Left out on the console's 形象 page: no close button. */
  onClose?: () => void
}) {
  const [tab, setTab] = useState<LooksTab>(initialTab)
  const tabs = (
    <div role="tablist" aria-label="形象" className="flex rounded-full bg-muted p-0.5">
      {(
        [
          ['stickers', '表情包'],
          ['pet', '桌宠'],
        ] as const
      ).map(([value, label]) => (
        <button
          key={value}
          type="button"
          role="tab"
          aria-selected={tab === value}
          onClick={() => setTab(value)}
          className={cn(
            'rounded-full px-4 py-1 text-sm font-medium transition-colors',
            tab === value ? 'bg-card text-foreground shadow-sm' : 'text-muted-foreground hover:text-foreground',
          )}
        >
          {label}
        </button>
      ))}
    </div>
  )
  return tab === 'pet' ? (
    <PetArt initialBot={initialBot} tabs={tabs} onClose={onClose} />
  ) : (
    <StickerPacks initialBot={initialBot} tabs={tabs} onClose={onClose} />
  )
}
