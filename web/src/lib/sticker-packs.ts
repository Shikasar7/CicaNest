/** 表情包管理: each companion's own packs of stickers, drawn by nest or uploaded. */

import type { Sticker } from '@/lib/api'

/** A sticker's picture. With its sha256 the browser keeps it for good; without, it checks with nest each time
 * (an id can be used again by another picture). `v=0` also leaves behind pictures kept by id alone, as an older
 * nest let browsers do. */
export const stickerImage = (id: number, sha?: string | null) =>
  `/api/stickers/${id}/image?v=${sha ? sha.slice(0, 12) : '0'}`

export type SlotState = 'empty' | 'queued' | 'drawing' | 'done' | 'failed'

export type Slot = {
  id: number
  pack_id: number
  position: number
  mood: string
  sticker_id: number | null
  /** The picture's sha256. Absent on an older nest. */
  sticker_sha?: string | null
  state: SlotState
  error: string
  /** 「全部重画」 leaves it. Absent on an older nest. */
  locked?: number
}

export type Pack = {
  id: number
  bot_id: string
  name: string
  style: string
  extra: string
  active: boolean
  created_at: number
  slots: Slot[]
}

/** A sticker pack in an installed plugin. */
export type PluginPack = { plugin: string; plugin_name: string; path: string; name: string; count: number }

export type PacksOverview = {
  bots: { bot_id: string; name: string; pack_id: number | null; done: number; total: number; desk_stickers: boolean }[]
  styles: { id: string; name: string }[]
  moods: string[]
  can_draw: boolean
}

export type BotPacks = {
  packs: Pack[]
  desk_stickers: boolean
  /** 「只用专属表情包里的表情」: in the desk chat she picks only from `own`. */
  own_only: boolean
  /** 「群里只发专属表情包」: in a platform's groups she sends her own only (default off: the collection). */
  group_own_only: boolean
  /** Her 专属表情包: the pack in use, then the other pictures that are hers alone. */
  own: Sticker[]
  has_avatar: boolean
  /** 表情回应: how often she puts an emoji on what you say in the desk chat. */
  reactions: 'off' | 'some' | 'often'
}

/** A sticker of the desk chat in a message: its picture and how it reads. */
export function stickerOf(segments: { type: string; data: Record<string, unknown> }[]): { id: number; label: string } | null {
  const found = segments.find((s) => s.type === 'sticker')
  const id = found?.data.id
  return typeof id === 'number' ? { id, label: String(found?.data.label ?? '表情') } : null
}
