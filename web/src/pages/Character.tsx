import { useEffect, useState } from 'react'

import { Segmented } from '@/components/Segmented'
import { Personas } from '@/pages/Personas'
import { Presets } from '@/pages/Presets'
import { Tones } from '@/pages/Tones'

type Tab = 'personas' | 'tones' | 'presets'

const HASHES: Record<Tab, string> = { personas: '#/personas', tones: '#/tones', presets: '#/presets' }

const tabOf = (): Tab =>
  (Object.entries(HASHES).find(([, hash]) => window.location.hash === hash)?.[0] as Tab | undefined) ?? 'personas'

/** 人设和语气: who a companion is, how she talks, and the 聊天预设 her chats may be laid out by; one page with a
 * tab each. #/personas, #/tones and #/presets all land here, on their own tab. */
export function Character() {
  const [tab, setTab] = useState<Tab>(tabOf)
  useEffect(() => {
    const update = () => setTab(tabOf())
    window.addEventListener('hashchange', update)
    return () => window.removeEventListener('hashchange', update)
  }, [])
  const choose = (next: Tab) => {
    // The address follows the tab, so a reload or a link keeps it.
    history.replaceState(null, '', HASHES[next])
    setTab(next)
  }
  return (
    <div className="flex flex-col gap-4">
      <Segmented
        label="人设、语气还是预设"
        options={[
          { value: 'personas', label: '人设' },
          { value: 'tones', label: '语气' },
          { value: 'presets', label: '聊天预设' },
        ]}
        value={tab}
        onChange={choose}
      />
      {tab === 'personas' ? <Personas /> : tab === 'tones' ? <Tones /> : <Presets />}
    </div>
  )
}
