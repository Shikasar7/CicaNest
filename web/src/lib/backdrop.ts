/** 聊天背景: what is drawn behind the messages of a private chat or a desk group, the same on every screen
 * (GET/PUT /api/chat-backdrop). One of the styles below, drawn in the theme's own colours (index.css,
 * `.backdrop-<id>`), or a picture of the user's own, cropped here to the shape of the chat. */

export type StyleId = 'plain' | 'dots' | 'grid' | 'glow' | 'flowers' | 'clouds' | 'night'

export type BackdropView = {
  style: StyleId | 'picture'
  /** How much of the page's background lies over the picture (%), so what is said stays easy to read. */
  veil: number
  /** When the uploaded picture last changed; null: none uploaded. */
  picture: number | null
}

export const STYLES: { id: StyleId; name: string }[] = [
  { id: 'dots', name: '圆点' },
  { id: 'plain', name: '素净' },
  { id: 'grid', name: '方格纸' },
  { id: 'glow', name: '晨光' },
  { id: 'flowers', name: '小花' },
  { id: 'clouds', name: '云朵' },
  { id: 'night', name: '星夜' },
]

export const DEFAULT: BackdropView = { style: 'dots', veil: 20, picture: null }
export const MAX_VEIL = 90

export const picturePath = (changed: number) => `/api/chat-backdrop/picture?v=${changed}`

// -- cropping a picture ----------------------------------------------------------------------------------------

export type Size = { w: number; h: number }
/** zoom: 1 = the picture just covers the frame; x, y: its centre's offset from the frame's, in frame px. */
export type Crop = { zoom: number; x: number; y: number }

export const MAX_ZOOM = 5
/** The widest picture uploaded (px); smaller pictures are never blown up. */
export const MAX_WIDTH = 2400

/** How a chat `width`×`height` px looks, kept between a tall phone and a very wide window. */
export const aspectOf = (width: number, height: number): number =>
  width > 0 && height > 0 ? Math.min(2.4, Math.max(0.45, width / height)) : 1.6

/** The crop frame for an aspect, fitting in `room` px wide and `tallest` px high. */
export function frameOf(aspect: number, room: number, tallest = 280): Size {
  const w = Math.max(160, Math.min(440, room))
  return w / aspect > tallest ? { w: Math.round(tallest * aspect), h: tallest } : { w, h: Math.round(w / aspect) }
}

const coverOf = (size: Size, frame: Size) => Math.max(frame.w / size.w, frame.h / size.h)
const clampTo = (value: number, limit: number) => Math.min(limit, Math.max(-limit, value))

/** Keep the picture covering the whole frame. */
export function clampCrop(crop: Crop, size: Size, frame: Size): Crop {
  const zoom = Math.min(MAX_ZOOM, Math.max(1, crop.zoom))
  const scale = coverOf(size, frame) * zoom
  return {
    zoom,
    x: clampTo(crop.x, (size.w * scale - frame.w) / 2),
    y: clampTo(crop.y, (size.h * scale - frame.h) / 2),
  }
}

/** Zoom to `zoom`, keeping the frame point (px, py) (relative to its centre) where it is. */
export function zoomAt(crop: Crop, size: Size, frame: Size, zoom: number, px = 0, py = 0): Crop {
  const next = Math.min(MAX_ZOOM, Math.max(1, zoom))
  const k = next / crop.zoom
  return clampCrop({ zoom: next, x: px - (px - crop.x) * k, y: py - (py - crop.y) * k }, size, frame)
}

/** Where the picture sits in the frame (px): for showing it while cropping. */
export function placed(size: Size, frame: Size, crop: Crop): { left: number; top: number; width: number; height: number } {
  const scale = coverOf(size, frame) * crop.zoom
  const width = size.w * scale
  const height = size.h * scale
  return { width, height, left: frame.w / 2 + crop.x - width / 2, top: frame.h / 2 + crop.y - height / 2 }
}

/** The part of the picture (its own px) that is cut out, and the size it is uploaded at. */
export function cutOf(size: Size, frame: Size, crop: Crop): { source: Size & { x: number; y: number }; out: Size } {
  const scale = coverOf(size, frame) * crop.zoom
  const at = placed(size, frame, crop)
  const source = { x: -at.left / scale, y: -at.top / scale, w: frame.w / scale, h: frame.h / scale }
  const w = Math.max(1, Math.round(Math.min(MAX_WIDTH, source.w)))
  return { source, out: { w, h: Math.max(1, Math.round((w * frame.h) / frame.w)) } }
}
