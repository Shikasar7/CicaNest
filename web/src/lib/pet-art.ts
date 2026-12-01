/** 在 app 里画桌宠 (「形象 → 桌宠」): a companion's desktop pet, drawn as five pose sheets and cut by nest. */

export type SheetState = 'empty' | 'queued' | 'drawing' | 'cutting' | 'done' | 'failed' | 'paused'

export type ArtSheet = {
  position: number
  title: string
  rows: number
  cols: number
  /** Each cell's action ("-": the standing pose that sets the size, not used) and what she does there. */
  cells: { action: string; hint: string }[]
  state: SheetState
  source: '' | 'drawn' | 'upload'
  painter: string
  painter_label: string
  /** What the 画法 could not do, as it said it. */
  note: string
  approved: boolean
  locked: boolean
  error: string
  checks: string[]
  dropped: number[]
  has_picture: boolean
  updated_at: number | null
}

export type ArtAction = { frames: number; fps: number; loop: boolean; from: [number, number][] }

export type Art = {
  id: number
  bot_id: string
  label: string
  rendering: 'pixel' | 'smooth'
  extra: string
  has_ref: boolean
  draft_rev: number
  live_rev: number
  live_at: number | null
  sheets: ArtSheet[]
  actions: Record<string, ArtAction>
  ready: boolean
}

export type Painting = {
  painter: string
  label: string
  ready: boolean
  why: string
  /** It can draw from her picture. */
  references: boolean
  waiting: number
}

export type ArtOverview = {
  bots: { bot_id: string; name: string; arts: number; live: boolean; has_avatar: boolean }[]
  painting: Painting
  drawn_today: number
}

export type BotArts = { arts: Art[]; painting: Painting; drawn_today: number }

export const BUSY = new Set<SheetState>(['queued', 'drawing', 'cutting'])

export const artFile = (art: Pick<Art, 'id'>, path: string, version: number | string) =>
  `/api/pet-art/${art.id}/files/${path}?v=${version}`

/** What each action is, for people. */
export const ACTION_NAMES: Record<string, string> = {
  idle: '平时',
  blink: '眨眼',
  smile: '笑',
  talk: '说话',
  think: '想事情',
  happy: '开心',
  wave: '挥手',
  walk: '走路',
  greet: '打招呼',
  sit: '坐下',
  yawn: '打哈欠',
  sleep: '睡觉',
  wake: '醒来',
  stretch: '伸懒腰',
  lifted: '被拎起来',
  shy: '害羞',
  pout: '闹脾气',
  peek: '偷看',
  surprised: '吓一跳',
  headpat: '摸你的头',
  patted: '被摸头',
  work: '干活',
  raise: '举手',
  sad: '沮丧',
}

/** The desktop app's stand-ins when an action is missing (desktop/src/pet/pet.js FALLBACK); '' : left out. */
export const FALLBACK: Record<string, string> = {
  smile: 'idle',
  talk: 'wave',
  think: 'idle',
  happy: 'wave',
  shy: 'idle',
  pout: 'idle',
  peek: 'idle',
  greet: 'wave',
  wave: 'idle',
  surprised: 'idle',
  work: 'think',
  raise: 'wave',
  sad: 'pout',
  sit: '',
  yawn: '',
  sleep: 'idle',
  wake: '',
  stretch: '',
  lifted: 'idle',
  headpat: 'wave',
  patted: 'shy',
  blink: 'idle',
  walk: 'idle',
}

/** What the desktop shows for `want` with these actions, following FALLBACK ('' : nothing). */
export function standIn(want: string, have: Record<string, unknown>): string {
  let action = want
  for (let n = 0; n < 6; n++) {
    if (have[action]) return action
    if (!(action in FALLBACK)) return ''
    action = FALLBACK[action]
    if (!action) return ''
  }
  return ''
}
