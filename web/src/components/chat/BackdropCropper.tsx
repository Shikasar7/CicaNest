import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react'
import { LoaderCircle, RotateCcw, ZoomIn, ZoomOut } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { clampCrop, cutOf, MAX_VEIL, MAX_ZOOM, placed, zoomAt, type Crop, type Size } from '@/lib/backdrop'

const START: Crop = { zoom: 1, x: 0, y: 0 }

async function render(image: HTMLImageElement, size: Size, frame: Size, crop: Crop): Promise<Blob> {
  const { source, out } = cutOf(size, frame, crop)
  const canvas = document.createElement('canvas')
  canvas.width = out.w
  canvas.height = out.h
  const context = canvas.getContext('2d')
  if (!context) throw new Error('浏览器不能处理这张图片')
  context.imageSmoothingQuality = 'high'
  context.drawImage(image, source.x, source.y, source.w, source.h, 0, 0, out.w, out.h)
  const encode = (type: string, quality: number) =>
    new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, type, quality))
  const webp = await encode('image/webp', 0.86)
  const blob = webp?.type === 'image/webp' ? webp : await encode('image/jpeg', 0.9)
  if (!blob) throw new Error('浏览器不能处理这张图片')
  return blob
}

/** Cut a picked picture to the shape of the chat: drag to move it, wheel, slider or +/- to zoom, arrow keys to
 * nudge, 0 to start over. Two little bubbles on it show how what is said will read, with the veil as set. */
export function BackdropCropper({
  src,
  frame,
  veil,
  onVeil,
  busy,
  onCancel,
  onPickAnother,
  onConfirm,
  onError,
}: {
  /** A data: URL (the chat window's CSP allows data: pictures, not blob:). */
  src: string
  /** The frame, px: the chat's own shape, made small. */
  frame: Size
  veil: number
  onVeil: (veil: number) => void
  busy: boolean
  onCancel: () => void
  onPickAnother: () => void
  onConfirm: (picture: Blob) => void
  onError: (message: string) => void
}) {
  const [image, setImage] = useState<{ element: HTMLImageElement; size: Size } | null>(null)
  const [crop, setCrop] = useState<Crop>(START)
  const [rendering, setRendering] = useState(false)
  const stage = useRef<HTMLDivElement>(null)
  const drag = useRef<{ pointer: number; x: number; y: number; from: Crop } | null>(null)
  const errorRef = useRef(onError)
  useEffect(() => {
    errorRef.current = onError
  })

  useEffect(() => {
    let current = true
    const element = new Image()
    element.onload = () => {
      if (!current) return
      setImage({ element, size: { w: element.naturalWidth, h: element.naturalHeight } })
      setCrop(START)
    }
    element.onerror = () => current && errorRef.current('这张图片打不开，换一张试试')
    element.src = src
    return () => {
      current = false
    }
  }, [src])

  // React's onWheel is passive, so the page would scroll too: listen directly to keep the wheel here.
  useEffect(() => {
    const node = stage.current
    if (!node || !image) return
    const onWheel = (event: WheelEvent) => {
      event.preventDefault()
      const box = node.getBoundingClientRect()
      const px = event.clientX - box.left - frame.w / 2
      const py = event.clientY - box.top - frame.h / 2
      setCrop((c) => zoomAt(c, image.size, frame, c.zoom * Math.exp(-event.deltaY * 0.0015), px, py))
    }
    node.addEventListener('wheel', onWheel, { passive: false })
    return () => node.removeEventListener('wheel', onWheel)
  }, [image, frame])

  if (!image) {
    return (
      <div className="grid place-items-center text-muted-foreground" style={{ height: frame.h }}>
        <LoaderCircle className="size-5 animate-spin" />
      </div>
    )
  }
  const { size } = image

  const onPointerDown = (event: PointerEvent<HTMLDivElement>) => {
    event.currentTarget.setPointerCapture(event.pointerId)
    drag.current = { pointer: event.pointerId, x: event.clientX, y: event.clientY, from: crop }
  }
  const onPointerMove = (event: PointerEvent<HTMLDivElement>) => {
    const d = drag.current
    if (!d || d.pointer !== event.pointerId) return
    setCrop(clampCrop({ ...d.from, x: d.from.x + event.clientX - d.x, y: d.from.y + event.clientY - d.y }, size, frame))
  }
  const onPointerUp = () => {
    drag.current = null
  }
  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const step = event.shiftKey ? 32 : 8
    const moves: Record<string, [number, number]> = {
      ArrowLeft: [step, 0],
      ArrowRight: [-step, 0],
      ArrowUp: [0, step],
      ArrowDown: [0, -step],
    }
    const move = moves[event.key]
    if (move) setCrop((c) => clampCrop({ ...c, x: c.x + move[0], y: c.y + move[1] }, size, frame))
    else if (event.key === '+' || event.key === '=') setCrop((c) => zoomAt(c, size, frame, c.zoom * 1.15))
    else if (event.key === '-') setCrop((c) => zoomAt(c, size, frame, c.zoom / 1.15))
    else if (event.key === '0') setCrop(START)
    else return
    event.preventDefault()
  }
  const confirm = async () => {
    setRendering(true)
    try {
      onConfirm(await render(image.element, size, frame, crop))
    } catch (e) {
      onError((e as Error).message)
    } finally {
      setRendering(false)
    }
  }
  const working = busy || rendering

  return (
    <div className="space-y-3">
      <div
        ref={stage}
        tabIndex={0}
        role="group"
        aria-roledescription="裁剪区域"
        aria-label="拖动调整位置，滚轮或 +、- 缩放，方向键微调，0 复原"
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={onPointerUp}
        onKeyDown={onKeyDown}
        style={{ width: frame.w, height: frame.h }}
        className="relative max-w-full cursor-grab touch-none overflow-hidden rounded-xl bg-muted shadow-sm ring-1 ring-border outline-none select-none active:cursor-grabbing focus-visible:ring-2 focus-visible:ring-primary"
      >
        <img src={src} alt="" draggable={false} style={placed(size, frame, crop)} className="pointer-events-none absolute max-w-none" />
        <div className="pointer-events-none absolute inset-0 bg-background" style={{ opacity: veil / 100 }} />
        <div className="pointer-events-none absolute inset-x-3 bottom-3 space-y-1.5 text-[10px]">
          <p className="w-fit max-w-[70%] rounded-2xl rounded-bl-md border bg-card px-2.5 py-1 shadow-sm">早安，今天也要好好吃饭哦</p>
          <p className="ml-auto w-fit max-w-[70%] rounded-2xl rounded-br-md bg-primary px-2.5 py-1 text-primary-foreground shadow-sm">
            好~
          </p>
        </div>
      </div>
      <div className="grid max-w-md grid-cols-[auto_1fr_auto] items-center gap-x-2 gap-y-3 text-xs text-muted-foreground">
        <ZoomOut className="size-4" aria-hidden />
        <input
          type="range"
          min={1}
          max={MAX_ZOOM}
          step={0.01}
          value={crop.zoom}
          aria-label="缩放"
          onChange={(e) => setCrop((c) => zoomAt(c, size, frame, Number(e.target.value)))}
          className="h-1 w-full cursor-pointer accent-primary"
        />
        <ZoomIn className="size-4" aria-hidden />
        <span>清楚</span>
        <input
          type="range"
          min={0}
          max={MAX_VEIL}
          step={5}
          value={veil}
          aria-label="淡一点"
          onChange={(e) => onVeil(Number(e.target.value))}
          className="h-1 w-full cursor-pointer accent-primary"
        />
        <span>淡一点</span>
      </div>
      <p className="text-xs text-muted-foreground">拖动挪位置，滚轮或滑块放大缩小；框就是聊天区的形状。</p>
      <div className="flex flex-wrap gap-2">
        <Button size="sm" disabled={working} onClick={() => void confirm()}>
          {working && <LoaderCircle className="size-3.5 animate-spin" />}
          用这张
        </Button>
        <Button size="sm" variant="outline" disabled={working} onClick={onPickAnother}>
          换一张
        </Button>
        <Button size="sm" variant="ghost" disabled={working} onClick={() => setCrop(START)} aria-label="复原">
          <RotateCcw className="size-3.5" />
        </Button>
        <Button size="sm" variant="ghost" disabled={working} onClick={onCancel}>
          取消
        </Button>
      </div>
    </div>
  )
}
