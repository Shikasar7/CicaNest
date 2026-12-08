/** 聊天预设 (the 「人设和语气 → 预设」 tab): what the items of a SillyTavern-style preset mean in nest, and the
 * edits the tab makes to a preset's list before it is saved whole (PATCH /api/presets/{id}). */

import type { PresetItem } from '@/lib/api'

/** The places nest fills (src/nest/core/presets.py FILLED), and what with. */
export const FILLED: Record<string, string> = {
  charDescription: 'nest 放人设、聊天规则和语气',
  worldInfoBefore: 'nest 放记忆、回忆档案和更早聊天的摘要',
  chatHistory: 'nest 放聊天记录，最后一条是新消息和这次回复的要求（时间、表情包、SKIP）',
}

export const ROLE_LABELS: Record<PresetItem['role'], string> = {
  system: '系统',
  user: '用户',
  assistant: '助手（她）',
}

/** Where an item goes, in a few words. */
export function placeLabel(item: PresetItem): string {
  if (item.marker) return FILLED[item.identifier] ?? 'nest 没有对应内容，留空'
  if (item.triggers.length > 0 && !item.triggers.includes('normal')) return '只在续写等时候发，nest 不会发'
  if (item.position !== 'chat') return '按列表顺序'
  return item.depth === 0 ? '插在聊天记录最后' : `插在聊天记录里，倒数第 ${item.depth} 条之前`
}

/** The list with the item at `from` moved to `to` (both clamped); the same list when nothing moves. */
export function moved<T>(items: T[], from: number, to: number): T[] {
  const target = Math.max(0, Math.min(items.length - 1, to))
  if (from < 0 || from >= items.length || from === target) return items
  const next = [...items]
  const [item] = next.splice(from, 1)
  next.splice(target, 0, item)
  return next
}

/** The list with one item changed. */
export function changed(items: PresetItem[], at: number, change: Partial<PresetItem>): PresetItem[] {
  return items.map((item, i) => (i === at ? { ...item, ...change } : item))
}

/** How many items are on, and how many characters they send (markers send nest's own). */
export function summary(items: PresetItem[]): { on: number; total: number; chars: number } {
  const on = items.filter((i) => i.enabled)
  return { on: on.length, total: items.length, chars: on.reduce((n, i) => n + i.content.length, 0) }
}

/** A new item of the user's own, with an identifier no other item has. */
export function newItem(items: PresetItem[]): PresetItem {
  const taken = new Set(items.map((i) => i.identifier))
  let n = items.length + 1
  while (taken.has(`custom-${n}`)) n += 1
  return {
    identifier: `custom-${n}`,
    name: '新条目',
    role: 'system',
    content: '',
    enabled: true,
    marker: false,
    position: 'list',
    depth: 4,
    order: 100,
    triggers: [],
  }
}

/** Whether two lists are the same (to know if there is anything to save). */
export function sameItems(a: PresetItem[], b: PresetItem[]): boolean {
  return JSON.stringify(a) === JSON.stringify(b)
}
