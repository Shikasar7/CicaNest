import { Looks, type LooksTab } from '@/components/chat/Looks'

/** 「形象」 in the console: each companion's 表情包 and 桌宠, the same as in the chat page's 「形象」.
 * `#/looks?tab=pet&bot=<id>` opens a tab and a companion. */
export function LooksPage() {
  const query = new URLSearchParams(window.location.hash.split('?')[1] ?? '')
  const tab: LooksTab = query.get('tab') === 'pet' ? 'pet' : 'stickers'
  return (
    <div className="flex h-[calc(100svh-9rem)] min-h-96 flex-col overflow-hidden rounded-3xl border bg-card shadow-sm">
      <Looks initialBot={query.get('bot')} initialTab={tab} />
    </div>
  )
}
