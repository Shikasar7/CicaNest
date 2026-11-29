/** 3D 小窝: ready-made furnishings to take over in one go, each for one kind of room (lib/dorm.ts gives the rooms'
 * sizes and doors, which stay as they are). Taking one over only changes what the user may change of a room: its
 * furniture, walls, floor and what hangs there. */

import { BEDROOM_KEY, type Furnished, type Kind, type Piece, type Turn } from './dorm.ts'
import type { FloorKind, HangKind, Hung, Look, WallKind } from './dorm-look.ts'

/** The kind of room a preset is for: a shared room's name, or 「卧室」 for anyone's own. */
export type RoomKind = '卧室' | '客厅' | '厨房' | '书房' | '阳台'

export type Preset = Furnished & { id: string; name: string; room: RoomKind }

const p = (kind: Kind, x: number, z: number, turn: Turn = 0): Piece => ({ kind, x, z, turn })
const look = (wall: WallKind, floor: FloorKind, ...hung: Hung[]): Look => ({ wall, floor, hung })
const right = (kind: HangKind, at: number, y: number): Hung => ({ kind, wall: 'right', at, y })
const left = (kind: HangKind, at: number, y: number): Hung => ({ kind, wall: 'left', at, y })

export const PRESETS: Preset[] = [
  // -- bedrooms ----------------------------------------------------------------------------------------------
  {
    id: 'bed-books',
    name: '书香卧室',
    room: '卧室',
    look: look('cream', 'walnut', right('sea', 10, 6), left('clock', 14, 8)),
    pieces: [
      p('mat', 4, 5),
      p('bed', 1, 0),
      p('lamp', 0, 0),
      p('nightstand', 4, 0),
      p('desk', 5, 0),
      p('shelf', 0, 6, 1),
      p('armchair', 7, 6),
      p('plant', 10, 9),
    ],
  },
  {
    id: 'bed-wa',
    name: '和风小屋',
    room: '卧室',
    look: look('cabin', 'tatami', right('fan', 10, 7), left('hangplant', 15, 6)),
    pieces: [
      p('bed', 1, 0),
      p('lantern', 0, 0),
      p('lantern', 4, 0),
      p('bench', 5, 0),
      p('mat', 3, 5),
      p('chess', 4, 6),
      p('teacart', 9, 4, 1),
      p('blossom', 0, 9),
      p('plant', 10, 9),
    ],
  },
  {
    id: 'bed-sea',
    name: '海边清爽',
    room: '卧室',
    look: look('waves', 'ash', right('sea', 10, 6), right('wreath', 3, 8), right('lights', 0, 10)),
    pieces: [
      p('mat', 4, 4),
      p('bed', 1, 0),
      p('lamp', 0, 0),
      p('nightstand', 4, 0),
      p('dresser', 5, 0),
      p('plant', 7, 0),
      p('wardrobe', 0, 6, 1),
      p('beanbag', 5, 5),
      p('beanbag', 8, 5),
    ],
  },
  {
    id: 'bed-cat',
    name: '星星猫窝',
    room: '卧室',
    look: look('stardust', 'oak', right('stars', 3, 6), right('lights', 0, 10), left('cat', 14, 5), left('moon', 17, 5)),
    pieces: [
      p('rug', 3, 3),
      p('catbed', 1, 0),
      p('lamp', 0, 0),
      p('nightstand', 5, 0),
      p('cattree', 6, 0),
      p('wardrobe', 0, 7, 1),
      p('fishpillow', 5, 5),
      p('beanbag', 8, 6),
      p('lantern', 0, 5),
      p('plant', 10, 9),
      p('plant', 0, 4),
    ],
  },
  {
    id: 'bed-tea',
    name: '黑白茶会',
    room: '卧室',
    look: look(
      'maid',
      'herringbone',
      right('photos', 9, 6),
      right('calendar', 14, 6),
      right('apron', 6, 4),
      left('clock', 16, 8),
      right('wreath', 3, 8),
    ),
    pieces: [
      p('rug', 3, 3),
      p('bed', 1, 0),
      p('lamp', 0, 0),
      p('nightstand', 4, 0),
      p('desk', 5, 0),
      p('teacart', 7, 5),
      p('wardrobe', 0, 7, 1),
      p('bistro', 3, 6),
      p('armchair', 8, 7),
      p('plant', 0, 5),
      p('plant', 10, 9),
    ],
  },
  {
    id: 'bed-hoard',
    name: '海浪宝库',
    room: '卧室',
    look: look('tide', 'ash', right('fan', 10, 6), left('moon', 13, 8), right('lights', 0, 10)),
    pieces: [
      p('rug', 3, 3),
      p('canopy', 1, 0),
      p('orb', 4, 0),
      p('lamp', 0, 0),
      p('hoard', 5, 0),
      p('lantern', 8, 0),
      p('shelf', 0, 6, 1),
      p('armchair', 2, 7),
      p('beanbag', 7, 6),
      p('plant', 10, 9),
      p('plant', 0, 5),
    ],
  },
  {
    id: 'bed-haitang',
    name: '海棠小筑',
    room: '卧室',
    look: look('haitang', 'walnut', right('haitang', 3, 5), left('mirror', 14, 3), right('hangplant', 15, 6)),
    pieces: [
      p('mat', 4, 5),
      p('bed', 1, 0),
      p('lamp', 0, 0),
      p('nightstand', 4, 0),
      p('vanity', 5, 0),
      p('blossom', 7, 0),
      p('chaise', 4, 6),
      p('wardrobe', 0, 7, 1),
      p('blossom', 0, 5),
      p('lantern', 10, 9),
      p('teacart', 8, 6, 1),
    ],
  },
  // -- living rooms ------------------------------------------------------------------------------------------
  {
    id: 'living-movie',
    name: '影音客厅',
    room: '客厅',
    look: look('sky', 'cloud', right('town', 3, 7), right('lights', 12, 10), left('cat', 14, 6)),
    pieces: [
      p('rug', 3, 3),
      p('sofa', 3, 0),
      p('armchair', 8, 0),
      p('lamp', 10, 0),
      p('tv', 0, 4, 1),
      p('table', 5, 4),
      p('beanbag', 4, 9),
      p('beanbag', 7, 9),
      p('plant', 0, 1),
      p('plant', 13, 11),
    ],
  },
  {
    id: 'living-cat',
    name: '猫咪客厅',
    room: '客厅',
    look: look('rosy', 'carpet', right('cat', 3, 7), right('photos', 12, 6), left('stars', 14, 5)),
    pieces: [
      p('rug', 3, 3),
      p('sofa', 4, 0),
      p('lamp', 2, 0),
      p('shelf', 9, 0),
      p('plant', 0, 1),
      p('tv', 0, 4, 1),
      p('fishpillow', 5, 5),
      p('cattree', 0, 9),
      p('beanbag', 4, 8),
      p('catbed', 9, 7),
    ],
  },
  {
    id: 'living-tea',
    name: '茶话客厅',
    room: '客厅',
    look: look('floral', 'herringbone', right('flower', 3, 6), right('clock', 10, 8), left('fruit', 14, 6)),
    pieces: [
      p('rug', 2, 3),
      p('chaise', 4, 0),
      p('lamp', 2, 0),
      p('teacart', 9, 0),
      p('plant', 0, 1),
      p('dining', 4, 4),
      p('shelf', 0, 7, 1),
      p('bistro', 9, 9),
      p('blossom', 13, 11),
    ],
  },
  // -- kitchens ----------------------------------------------------------------------------------------------
  {
    id: 'kitchen-breakfast',
    name: '早餐厨房',
    room: '厨房',
    look: look('lemon', 'rose', right('calendar', 1, 6), right('fruit', 11, 7), left('clock', 14, 8)),
    pieces: [
      p('fridge', 0, 0),
      p('counter', 2, 0),
      p('stove', 4, 0),
      p('sink', 6, 0),
      p('counter', 8, 0),
      p('teacart', 0, 5, 1),
      p('mat', 4, 4),
      p('bistro', 4, 5),
      p('plant', 0, 8),
      p('lamp', 11, 9),
    ],
  },
  {
    id: 'kitchen-brick',
    name: '红砖小馆',
    room: '厨房',
    look: look('clay', 'checker', right('shelf', 2, 7), right('flags', 10, 9), left('calendar', 14, 6)),
    pieces: [
      p('stove', 0, 0),
      p('sink', 2, 0),
      p('counter', 4, 0),
      p('fridge', 6, 0),
      p('counter', 8, 0),
      p('dresser', 0, 4, 1),
      p('dining', 4, 5),
      p('plant', 0, 8),
      p('lantern', 11, 9),
    ],
  },
  // -- studies -----------------------------------------------------------------------------------------------
  {
    id: 'study-paint',
    name: '画室',
    room: '书房',
    look: look('white', 'ash', right('hills', 1, 6), right('sea', 11, 6), left('town', 13, 6)),
    pieces: [
      p('shelf', 0, 0),
      p('lamp', 4, 0),
      p('desk', 5, 0),
      p('easel', 2, 4),
      p('easel', 6, 4),
      p('mat', 2, 6),
      p('beanbag', 8, 7),
      p('planter', 0, 6, 1),
      p('plant', 11, 9),
    ],
  },
  {
    id: 'study-books',
    name: '图书角',
    room: '书房',
    look: look('cabin', 'walnut', left('clock', 14, 8), left('hangplant', 17, 6)),
    pieces: [
      p('shelf', 0, 0),
      p('shelf', 3, 0),
      p('shelf', 6, 0),
      p('shelf', 0, 6, 1),
      p('mat', 3, 4),
      p('armchair', 3, 4),
      p('lamp', 5, 4),
      p('armchair', 6, 4),
      p('table', 4, 7),
      p('beanbag', 9, 7),
      p('plant', 11, 9),
    ],
  },
  // -- balconies ---------------------------------------------------------------------------------------------
  {
    id: 'balcony-garden',
    name: '小花园',
    room: '阳台',
    look: look('garden', 'deck', right('lights', 0, 10), right('wreath', 10, 6), right('hangplant', 16, 6)),
    pieces: [
      p('planter', 0, 0, 1),
      p('planter', 0, 4, 1),
      p('plant', 1, 0),
      p('blossom', 2, 0),
      p('bench', 4, 0),
      p('plant', 7, 0),
      p('lantern', 9, 0),
      p('mat', 4, 3),
      p('bistro', 5, 4),
      p('plant', 13, 7),
    ],
  },
  {
    id: 'balcony-stars',
    name: '星空露台',
    room: '阳台',
    look: look('starry', 'stone', right('moon', 9, 7), right('stars', 12, 5), right('lights', 0, 10)),
    pieces: [
      p('lantern', 2, 0),
      p('chaise', 3, 0),
      p('lantern', 7, 0),
      p('teacart', 9, 0),
      p('planter', 0, 2, 1),
      p('mat', 3, 3),
      p('beanbag', 4, 4),
      p('beanbag', 8, 4),
      p('plant', 13, 7),
    ],
  },
]

/** What kind of room a room of the 小窝 is (its key: a shared room's name, or 「卧室:」 and whose it is). */
export const roomKindOf = (key: string): RoomKind => (key.startsWith(BEDROOM_KEY) ? '卧室' : (key as RoomKind))

export const presetsFor = (key: string): Preset[] => PRESETS.filter((preset) => preset.room === roomKindOf(key))

export const presetOf = (id: string): Preset | undefined => PRESETS.find((preset) => preset.id === id)

/** What is saved of a room furnished as a preset; null: none (it stays as it comes). */
export function furnishingOf(id: string): Furnished | null {
  const preset = presetOf(id)
  return preset ? furnishedOf(preset) : null
}

/** Only what is kept of a room: to save, or to compare with what the room is now. */
export const furnishedOf = ({ pieces, look }: Furnished): Furnished => ({ pieces, look })

/** Whether the room is furnished as the preset is. */
export const isAs = (room: Furnished, preset: Furnished): boolean =>
  JSON.stringify(furnishedOf(room)) === JSON.stringify(furnishedOf(preset))
