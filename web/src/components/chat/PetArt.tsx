import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Check, ClipboardCopy, Download, ImageUp, LoaderCircle, Lock, LockOpen, Monitor, Plus, RefreshCw, Sparkles, Trash2, X } from 'lucide-react'

import { BotGlyph } from '@/components/BotGlyph'
import { getJson, sendBlob, sendJson } from '@/lib/api'
import { useLive } from '@/lib/live'
import { useLiveData } from '@/lib/live-data'
import {
  ACTION_NAMES,
  BUSY,
  artFile,
  standIn,
  type Art,
  type ArtOverview,
  type ArtSheet,
  type BotArts,
  type Painting,
} from '@/lib/pet-art'
import { cn } from '@/lib/utils'

/** 「形象 → 桌宠」: draw a companion's desktop pet. Sheet 1 first (it settles her look), then the other four
 * drawn from it; each sheet cut into frames by nest; 「放到桌面上」 hands the set to the desktop app. */

const STATE_WORDS: Record<string, string> = {
  empty: '还没画',
  queued: '排队中',
  drawing: '在画',
  cutting: '在切',
  done: '好了',
  failed: '没画成',
  paused: '先停着',
}
const MINUTES_PER_SHEET = 1.5
const ALL_ACTIONS = Object.keys(ACTION_NAMES)

function when(seconds: number | null): string {
  if (!seconds) return ''
  const d = new Date(seconds * 1000)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getMonth() + 1}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

/** What drawing `n` sheets costs with this 画法, said before it starts. */
function cost(painting: Painting, n: number): string {
  if (painting.painter === 'codex')
    return `用 ${painting.label} 画 ${n} 张，大约 ${Math.max(1, Math.round(n * MINUTES_PER_SHEET))} 分钟，用 ${n} 次 ChatGPT 订阅的画图额度`
  if (painting.painter.startsWith('comfyui:'))
    return `用你电脑上的 ${painting.label} 画 ${n} 张，不花钱，画的时候显卡会忙`
  return `用 ${painting.label} 画 ${n} 张，按它的价钱算`
}

/** One action, playing, from the draft's strip of frames. */
function ActionTile({ art, action, dark }: { art: Art; action: string; dark: boolean }) {
  const found = art.actions[action]
  const [frame, setFrame] = useState(0)
  useEffect(() => {
    if (!found || found.frames < 2) return
    const timer = window.setInterval(() => setFrame((f) => (f + 1) % found.frames), 1000 / Math.max(0.5, found.fps))
    return () => window.clearInterval(timer)
  }, [found])
  const size = 96
  const stand = found ? '' : standIn(action, art.actions)
  return (
    <figure className="flex flex-col items-center gap-1">
      <div
        className={cn(
          'grid size-24 place-items-center overflow-hidden rounded-2xl border',
          dark ? 'bg-[#282c34]' : 'bg-muted/40',
        )}
      >
        {found ? (
          <div
            role="img"
            aria-label={ACTION_NAMES[action] ?? action}
            style={{
              width: size,
              height: size,
              backgroundImage: `url(${artFile(art, `draft/${action}.png`, art.draft_rev)})`,
              backgroundSize: `${found.frames * 100}% 100%`,
              backgroundPosition: found.frames > 1 ? `${(frame % found.frames) * (100 / (found.frames - 1))}% 0` : '0 0',
              imageRendering: art.rendering === 'pixel' ? 'pixelated' : 'auto',
            }}
          />
        ) : (
          <span className="px-2 text-center text-[11px] text-muted-foreground">
            {stand ? `先用「${ACTION_NAMES[stand]}」代替` : '没有就不演'}
          </span>
        )}
      </div>
      <figcaption className="text-xs">
        {ACTION_NAMES[action] ?? action}
        {found && <span className="text-muted-foreground"> ×{found.frames}</span>}
      </figcaption>
    </figure>
  )
}

function SheetCard({
  art,
  sheet,
  painting,
  onMessage,
}: {
  art: Art
  sheet: ArtSheet
  painting: Painting
  onMessage: (message: string) => void
}) {
  const [working, setWorking] = useState(false)
  const [copied, setCopied] = useState(false)
  const input = useRef<HTMLInputElement>(null)
  const busy = BUSY.has(sheet.state)
  const first = art.sheets[0]
  const waitsForFirst = sheet.position > 1 && !first.approved

  const act = async (action: () => Promise<unknown>) => {
    setWorking(true)
    onMessage('')
    try {
      await action()
    } catch (e) {
      onMessage((e as Error).message)
    } finally {
      setWorking(false)
    }
  }
  const copyRules = () =>
    act(async () => {
      const got = await getJson<{ prompt: string }>(`/api/pet-art/${art.id}/sheets/${sheet.position}/prompt`)
      await navigator.clipboard.writeText(got.prompt)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1800)
    })
  const toggleFrame = (n: number) =>
    act(() =>
      sendJson('PATCH', `/api/pet-art/${art.id}/sheets/${sheet.position}`, {
        dropped: sheet.dropped.includes(n) ? sheet.dropped.filter((d) => d !== n) : [...sheet.dropped, n],
      }),
    )

  return (
    <div className="flex flex-col gap-2 rounded-2xl border bg-card p-3 shadow-sm">
      <div className="flex items-center gap-2">
        <span className="text-sm font-semibold">
          第 {sheet.position} 张 · {sheet.title}
        </span>
        <span className="text-xs text-muted-foreground">
          {sheet.rows}×{sheet.cols}
        </span>
        <span
          className={cn(
            'ml-auto flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px]',
            sheet.state === 'done' ? 'bg-primary/10 text-primary' : 'bg-muted text-muted-foreground',
          )}
        >
          {busy && <LoaderCircle className="size-3 animate-spin motion-reduce:animate-none" />}
          {sheet.source === 'upload' && sheet.state === 'done' ? '自己的' : STATE_WORDS[sheet.state]}
          {sheet.position === 1 && sheet.approved && ' · 定了'}
        </span>
      </div>
      {sheet.has_picture ? (
        <a href={artFile(art, `sheets/${sheet.position}.png`, sheet.updated_at ?? 0)} target="_blank" rel="noreferrer">
          <img
            src={artFile(art, `sheets/${sheet.position}.png`, sheet.updated_at ?? 0)}
            alt={`第 ${sheet.position} 张姿势表`}
            className="aspect-[3/2] w-full rounded-xl border bg-muted/30 object-contain"
          />
        </a>
      ) : (
        <div className="grid aspect-[3/2] w-full place-items-center rounded-xl border border-dashed text-xs text-muted-foreground">
          {waitsForFirst ? '第一张定了再画' : busy ? '画好会出现在这里' : '还没画'}
        </div>
      )}
      {sheet.painter_label && <p className="text-[11px] text-muted-foreground">用 {sheet.painter_label} 画的</p>}
      {sheet.note && <p className="text-xs text-muted-foreground">画法说：{sheet.note}</p>}
      {sheet.error && <p className="text-xs text-destructive">{sheet.error}</p>}
      {sheet.checks.length > 0 && (
        <ul className="space-y-0.5 text-xs text-amber-700 dark:text-amber-400">
          {sheet.checks.map((c) => (
            <li key={c}>· {c}</li>
          ))}
        </ul>
      )}
      {sheet.state === 'done' && (
        <div className="flex flex-wrap gap-1">
          {sheet.cells.map((cell, n) =>
            cell.action === '-' ? null : (
              <button
                key={n}
                type="button"
                disabled={working || cell.action === 'walk' || (sheet.position === 1 && n === 0)}
                onClick={() => void toggleFrame(n)}
                title={cell.action === 'walk' ? '走路的帧不能去掉' : sheet.dropped.includes(n) ? '放回来' : '这一帧不要'}
                className={cn(
                  'rounded-full border px-2 py-0.5 text-[11px] disabled:opacity-60',
                  sheet.dropped.includes(n) ? 'border-dashed text-muted-foreground line-through' : 'hover:border-primary',
                )}
              >
                {n + 1} {ACTION_NAMES[cell.action] ?? cell.action}
              </button>
            ),
          )}
        </div>
      )}
      <div className="mt-auto flex flex-wrap gap-1.5">
        <button
          type="button"
          disabled={working || busy || !painting.ready || waitsForFirst}
          onClick={() => void act(() => sendJson('POST', `/api/pet-art/${art.id}/draw`, { sheets: [sheet.position] }))}
          className="flex items-center gap-1 rounded-full border px-2.5 py-1 text-xs hover:border-primary hover:text-primary disabled:opacity-50"
        >
          <RefreshCw className="size-3" />
          {sheet.has_picture ? '重画' : '画这张'}
        </button>
        <button
          type="button"
          disabled={working || busy}
          onClick={() => input.current?.click()}
          className="flex items-center gap-1 rounded-full border px-2.5 py-1 text-xs hover:border-primary hover:text-primary disabled:opacity-50"
        >
          <ImageUp className="size-3" />
          换成我画的
        </button>
        <button
          type="button"
          disabled={working}
          onClick={() => void copyRules()}
          className="flex items-center gap-1 rounded-full border px-2.5 py-1 text-xs hover:border-primary hover:text-primary disabled:opacity-50"
        >
          {copied ? <Check className="size-3" /> : <ClipboardCopy className="size-3" />}
          {copied ? '复制好了' : '复制规则'}
        </button>
        {sheet.state === 'done' && (
          <button
            type="button"
            disabled={working}
            onClick={() =>
              void act(() => sendJson('PATCH', `/api/pet-art/${art.id}/sheets/${sheet.position}`, { locked: !sheet.locked }))
            }
            aria-pressed={sheet.locked}
            title="锁住的「全部重画」不动"
            className={cn(
              'flex items-center gap-1 rounded-full border px-2.5 py-1 text-xs',
              sheet.locked ? 'border-primary text-primary' : 'text-muted-foreground hover:text-foreground',
            )}
          >
            {sheet.locked ? <Lock className="size-3" /> : <LockOpen className="size-3" />}
            {sheet.locked ? '锁住了' : '锁住'}
          </button>
        )}
        <input
          ref={input}
          type="file"
          accept="image/png,image/jpeg,image/webp"
          className="hidden"
          onChange={(e) => {
            const picked = e.target.files?.[0]
            e.target.value = ''
            if (picked) void act(() => sendBlob(`/api/pet-art/${art.id}/sheets/${sheet.position}`, picked))
          }}
        />
      </div>
    </div>
  )
}

function ArtEditor({
  art,
  name,
  painting,
  onMessage,
  onDeleted,
}: {
  art: Art
  name: string
  painting: Painting
  onMessage: (message: string) => void
  onDeleted: () => void
}) {
  const [extra, setExtra] = useState(art.extra)
  const [label, setLabel] = useState(art.label)
  const [deleting, setDeleting] = useState(false)
  const [dark, setDark] = useState(true)
  const refInput = useRef<HTMLInputElement>(null)
  const first = art.sheets[0]
  const missing = art.sheets.filter((s) => s.position > 1 && ['empty', 'failed', 'paused'].includes(s.state)).length
  const anyBusy = art.sheets.some((s) => BUSY.has(s.state))

  const run = async (action: () => Promise<unknown>) => {
    onMessage('')
    try {
      await action()
    } catch (e) {
      onMessage((e as Error).message)
    }
  }
  const draw = (sheets: number[] | 'missing' | 'all') =>
    run(async () => {
      const got = await sendJson<{ queued: number; waiting: number }>('POST', `/api/pet-art/${art.id}/draw`, { sheets })
      onMessage(
        `排好了 ${got.queued} 张${got.waiting > got.queued ? `，前面还有 ${got.waiting - got.queued} 张` : ''}，画好一张切一张，不用守着。`,
      )
    })

  let step: ReactNode = null
  if (first.state === 'empty' || (first.state === 'failed' && !first.has_picture)) {
    step = (
      <div className="flex flex-wrap items-center gap-3">
        <button
          type="button"
          disabled={!painting.ready}
          onClick={() => void draw([1])}
          className="flex items-center gap-1.5 rounded-full bg-primary px-4 py-1.5 text-sm font-medium text-primary-foreground disabled:opacity-50"
        >
          <Sparkles className="size-4" />
          先画第一张定样子
        </button>
        <span className="text-xs text-muted-foreground">{cost(painting, 1)}</span>
      </div>
    )
  } else if (first.state === 'done' && !first.approved) {
    step = (
      <div className="flex flex-wrap items-center gap-3">
        <span className="text-sm">第一张画好了：{name}像不像？下面能看到她动起来的样子。</span>
        <button
          type="button"
          onClick={() => void run(() => sendJson('PUT', `/api/pet-art/${art.id}/approve`, { approved: true }))}
          className="flex items-center gap-1.5 rounded-full bg-primary px-4 py-1.5 text-sm font-medium text-primary-foreground"
        >
          <Check className="size-4" />
          就这样
        </button>
        <button
          type="button"
          disabled={!painting.ready}
          onClick={() => void draw([1])}
          className="flex items-center gap-1 rounded-full border px-3 py-1.5 text-sm hover:border-primary hover:text-primary disabled:opacity-50"
        >
          <RefreshCw className="size-3.5" />
          重画（可以先改「另外的要求」）
        </button>
      </div>
    )
  } else if (first.approved && missing > 0) {
    step = (
      <div className="flex flex-wrap items-center gap-3">
        <button
          type="button"
          disabled={!painting.ready || anyBusy}
          onClick={() => void draw('missing')}
          className="flex items-center gap-1.5 rounded-full bg-primary px-4 py-1.5 text-sm font-medium text-primary-foreground disabled:opacity-50"
        >
          <Sparkles className="size-4" />
          接着画剩下 {missing} 张
        </button>
        <span className="text-xs text-muted-foreground">
          {cost(painting, missing)}。只画了前几张也能先放到桌面上，没画的动作先用相近的代替。
        </span>
      </div>
    )
  }

  return (
    <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-5">
      <div className="flex flex-wrap items-center gap-2">
        <input
          value={label}
          maxLength={20}
          onChange={(e) => setLabel(e.target.value)}
          onBlur={() => label.trim() && label !== art.label && void run(() => sendJson('PATCH', `/api/pet-art/${art.id}`, { label }))}
          aria-label="皮肤名字（桌宠右键「皮肤」里显示）"
          className="w-36 rounded-full border bg-background px-3 py-1 text-sm outline-none focus:border-primary"
        />
        <span className="text-xs text-muted-foreground">{art.rendering === 'pixel' ? '像素风' : '手绘风'}</span>
        <span className="ml-auto flex flex-wrap items-center gap-1.5">
          <span className="text-xs text-muted-foreground">
            {art.live_rev ? `桌面上是 ${when(art.live_at)} 的版本` : '还没放到桌面上'}
          </span>
          <button
            type="button"
            disabled={!art.ready}
            onClick={() =>
              void run(async () => {
                await sendJson('POST', `/api/pet-art/${art.id}/publish`)
                onMessage(`放好了：桌面端连着 nest 的话，几秒内${name}就会换上这一套（右键「皮肤」里也能选）。`)
              })
            }
            className="flex items-center gap-1.5 rounded-full bg-primary px-3.5 py-1 text-sm font-medium text-primary-foreground disabled:opacity-50"
          >
            <Monitor className="size-3.5" />
            放到桌面上
          </button>
          {art.ready && (
            <a
              href={`/api/pet-art/${art.id}/plugin`}
              download
              className="flex items-center gap-1 rounded-full border px-3 py-1 text-sm text-muted-foreground hover:text-foreground"
            >
              <Download className="size-3.5" />
              存成插件包
            </a>
          )}
          <button
            type="button"
            disabled={anyBusy}
            onClick={() =>
              deleting
                ? void run(async () => {
                    setDeleting(false)
                    await sendJson('DELETE', `/api/pet-art/${art.id}`)
                    onDeleted()
                  })
                : setDeleting(true)
            }
            className={cn(
              'flex items-center gap-1 rounded-full px-3 py-1 text-sm disabled:opacity-50',
              deleting ? 'bg-destructive text-white' : 'border text-muted-foreground hover:text-destructive',
            )}
          >
            <Trash2 className="size-3.5" />
            {deleting ? '连图一起删掉？' : '删除'}
          </button>
        </span>
      </div>

      <div className="flex flex-wrap items-center gap-3 rounded-2xl bg-muted/40 px-4 py-3 text-sm">
        <span className="text-muted-foreground">照着画：</span>
        {art.has_ref ? (
          <>
            <img src={artFile(art, 'ref.png', art.draft_rev)} alt="全身参考图" className="h-12 rounded-lg border object-contain" />
            <button
              type="button"
              onClick={() => void run(() => sendJson('DELETE', `/api/pet-art/${art.id}/ref`))}
              className="text-xs text-muted-foreground underline-offset-2 hover:underline"
            >
              不用这张，用头像
            </button>
          </>
        ) : (
          <>
            <span>她的头像</span>
            <button
              type="button"
              onClick={() => refInput.current?.click()}
              className="text-xs text-primary underline-offset-2 hover:underline"
            >
              另传一张全身图（头像只有头的话，衣服会是模型编的）
            </button>
          </>
        )}
        <input
          ref={refInput}
          type="file"
          accept="image/png,image/jpeg,image/webp"
          className="hidden"
          onChange={(e) => {
            const picked = e.target.files?.[0]
            e.target.value = ''
            if (picked) void run(() => sendBlob(`/api/pet-art/${art.id}/ref`, picked))
          }}
        />
        <label className="flex min-w-64 flex-1 items-center gap-2">
          <span className="shrink-0 text-muted-foreground">另外的要求</span>
          <input
            value={extra}
            maxLength={200}
            placeholder="比如：穿冬装、头发再长一点"
            onChange={(e) => setExtra(e.target.value)}
            onBlur={() => extra !== art.extra && void run(() => sendJson('PATCH', `/api/pet-art/${art.id}`, { extra }))}
            className="min-w-0 flex-1 rounded-full border bg-background px-3 py-1 text-sm outline-none focus:border-primary"
          />
        </label>
      </div>

      {step}

      <div className="grid gap-3 [grid-template-columns:repeat(auto-fill,minmax(15rem,1fr))]">
        {art.sheets.map((sheet) => (
          <SheetCard key={sheet.position} art={art} sheet={sheet} painting={painting} onMessage={onMessage} />
        ))}
      </div>

      {Object.keys(art.actions).length > 0 && (
        <section className="space-y-3">
          <div className="flex items-center gap-3">
            <h3 className="text-sm font-semibold">她在桌面上的样子</h3>
            <span className="text-xs text-muted-foreground">
              {Object.keys(art.actions).length} 个动作、{Object.values(art.actions).reduce((n, a) => n + a.frames, 0)} 帧（草稿）
            </span>
            <button
              type="button"
              onClick={() => setDark((d) => !d)}
              className="ml-auto rounded-full border px-3 py-0.5 text-xs text-muted-foreground hover:text-foreground"
            >
              {dark ? '浅色底' : '深色底'}
            </button>
          </div>
          <div className="grid gap-3 [grid-template-columns:repeat(auto-fill,minmax(6.5rem,1fr))]">
            {ALL_ACTIONS.map((action) => (
              <ActionTile key={action} art={art} action={action} dark={dark} />
            ))}
          </div>
        </section>
      )}
    </div>
  )
}

function NewArt({
  botId,
  name,
  painting,
  first,
  onMade,
  onMessage,
}: {
  botId: string
  name: string
  painting: Painting
  first: boolean
  onMade: (art: Art) => void
  onMessage: (message: string) => void
}) {
  const [rendering, setRendering] = useState<'pixel' | 'smooth'>('pixel')
  const [extra, setExtra] = useState('')
  const [working, setWorking] = useState(false)
  const make = async () => {
    setWorking(true)
    onMessage('')
    try {
      onMade(await sendJson<Art>('POST', '/api/pet-art', { bot_id: botId, rendering, extra }))
    } catch (e) {
      onMessage((e as Error).message)
    } finally {
      setWorking(false)
    }
  }
  return (
    <div className="mx-auto flex max-w-lg flex-col gap-4 p-8 text-sm">
      <p className="text-muted-foreground">
        {first ? `${name}还没有 nest 画的桌宠。` : `再给${name}画一套（会成为她的另一套皮肤）。`}
        nest 会照她的头像画五张姿势表（站、走、坐和睡、小脾气、干活），切成 50 多帧，你看过动起来的样子再放到桌面上。
        先画第一张定样子，满意了再画其余的。
      </p>
      <div className="flex items-center gap-3">
        <span className="text-muted-foreground">画风</span>
        <div role="radiogroup" aria-label="画风" className="flex rounded-full bg-muted p-0.5">
          {(
            [
              ['pixel', '像素'],
              ['smooth', '手绘'],
            ] as const
          ).map(([value, text]) => (
            <button
              key={value}
              type="button"
              role="radio"
              aria-checked={rendering === value}
              onClick={() => setRendering(value)}
              className={cn(
                'rounded-full px-4 py-0.5 text-xs',
                rendering === value ? 'bg-primary text-primary-foreground shadow-sm' : 'hover:text-foreground',
              )}
            >
              {text}
            </button>
          ))}
        </div>
      </div>
      <input
        value={extra}
        maxLength={200}
        onChange={(e) => setExtra(e.target.value)}
        placeholder="另外的要求（可不填），比如：穿冬装"
        className="rounded-full border bg-background px-4 py-1.5 outline-none focus:border-primary"
      />
      <button
        type="button"
        disabled={working}
        onClick={() => void make()}
        className="flex items-center justify-center gap-1.5 self-start rounded-full bg-primary px-5 py-2 font-medium text-primary-foreground disabled:opacity-50"
      >
        <Plus className="size-4" />
        开一套
      </button>
      <p className="text-xs text-muted-foreground">
        {painting.ready && `一整套是五张：${cost(painting, 5)}。`}
        也可以开一套以后「复制规则」，用别的生图工具画好传上来。
      </p>
    </div>
  )
}

export function PetArt({
  initialBot,
  tabs,
  onClose,
}: {
  initialBot: string | null
  tabs: ReactNode
  /** Left out on the console's 形象 page: no close button. */
  onClose?: () => void
}) {
  const { stickersVersion, botsVersion } = useLive()
  const overview = useLiveData<ArtOverview>('/api/pet-art', [stickersVersion, botsVersion])
  const [botId, setBotId] = useState<string | null>(initialBot)
  const bot = overview.data?.bots.find((b) => b.bot_id === botId) ?? overview.data?.bots[0] ?? null
  const detail = useLiveData<BotArts>(
    bot ? `/api/pet-art/bots/${encodeURIComponent(bot.bot_id)}` : '/api/pet-art',
    [stickersVersion],
  )
  const arts = bot && detail.data && 'arts' in detail.data ? detail.data : null
  const [artId, setArtId] = useState<number | null>(null)
  const [adding, setAdding] = useState(false)
  const art = adding ? null : (arts?.arts.find((a) => a.id === artId) ?? arts?.arts[0] ?? null)
  const [message, setMessage] = useState('')
  const painting = arts?.painting ?? overview.data?.painting ?? null

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex items-center gap-3 border-b px-5 py-3">
        {tabs}
        {painting && (
          <span className="hidden text-xs text-muted-foreground sm:inline">
            {painting.ready ? `用 ${painting.label} 画` : '还不能画'} ·{' '}
            <a href="#/painting" className="text-primary underline-offset-2 hover:underline">
              在「画图」页换
            </a>
            {overview.data && overview.data.drawn_today > 0 && ` · 今天画了 ${overview.data.drawn_today} 张`}
          </span>
        )}
        {onClose && (
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭"
            className="ml-auto grid size-8 place-items-center rounded-full text-muted-foreground hover:bg-muted hover:text-foreground"
          >
            <X className="size-4" />
          </button>
        )}
      </div>
      <div className="flex min-h-0 flex-1">
        <ul className="w-52 shrink-0 space-y-1 overflow-y-auto border-r bg-muted/30 p-2">
          {overview.data?.bots.map((b) => (
            <li key={b.bot_id}>
              <button
                type="button"
                onClick={() => {
                  setBotId(b.bot_id)
                  setArtId(null)
                  setAdding(false)
                  setMessage('')
                }}
                aria-current={bot?.bot_id === b.bot_id ? 'true' : undefined}
                className={cn(
                  'flex w-full items-center gap-2.5 rounded-2xl px-2.5 py-2 text-left',
                  bot?.bot_id === b.bot_id ? 'bg-card shadow-sm ring-1 ring-border' : 'hover:bg-card/60',
                )}
              >
                <BotGlyph name={b.name} id={b.bot_id} size="md" />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm font-semibold">{b.name}</span>
                  <span className="text-xs text-muted-foreground">
                    {b.live ? '在桌面上' : b.arts ? `${b.arts} 套，还没放上去` : '还没画'}
                  </span>
                </span>
              </button>
            </li>
          ))}
        </ul>
        {bot && arts && painting ? (
          <div className="flex min-h-0 min-w-0 flex-1 flex-col">
            <div className="flex flex-wrap items-center gap-2 border-b px-5 py-2.5">
              {arts.arts.map((a) => (
                <button
                  key={a.id}
                  type="button"
                  onClick={() => {
                    setArtId(a.id)
                    setAdding(false)
                    setMessage('')
                  }}
                  aria-pressed={a.id === art?.id}
                  className={cn(
                    'flex items-center gap-1.5 rounded-full border px-3 py-1 text-sm',
                    a.id === art?.id ? 'border-primary bg-primary/10 text-primary' : 'text-muted-foreground hover:text-foreground',
                  )}
                >
                  {a.label}
                  {a.live_rev > 0 && <span className="rounded-full border border-current px-1.5 text-[10px] leading-4">桌面上</span>}
                </button>
              ))}
              {arts.arts.length > 0 && arts.arts.length < 5 && (
                <button
                  type="button"
                  onClick={() => setAdding(true)}
                  aria-pressed={adding}
                  className="flex items-center gap-1 rounded-full border border-dashed px-3 py-1 text-sm text-muted-foreground hover:text-foreground"
                >
                  <Plus className="size-3.5" />
                  再画一套
                </button>
              )}
            </div>
            {!painting.ready && (
              <p className="border-b bg-muted/50 px-5 py-2 text-sm">
                现在还画不了：{painting.why}。{' '}
                <a href="#/painting" className="text-primary underline-offset-2 hover:underline">
                  去「画图」页
                </a>
                ，或者「复制规则」用别的工具画好传上来。
              </p>
            )}
            {painting.ready && !painting.references && (
              <p className="border-b bg-amber-50 px-5 py-2 text-sm text-amber-800 dark:bg-amber-950/40 dark:text-amber-300">
                「桌宠」现在用的 {painting.label} 不能照头像画：几张之间可能不像同一个人。想要像，在「画图」页给桌宠换一种能照参考图的画法。
              </p>
            )}
            {message && (
              <p role="status" className="border-b bg-muted/50 px-5 py-2 text-sm">
                {message}
              </p>
            )}
            {art ? (
              <ArtEditor
                key={art.id}
                art={art}
                name={bot.name}
                painting={painting}
                onMessage={setMessage}
                onDeleted={() => setArtId(null)}
              />
            ) : (
              <NewArt
                botId={bot.bot_id}
                name={bot.name}
                painting={painting}
                first={arts.arts.length === 0}
                onMade={(made) => {
                  setAdding(false)
                  setArtId(made.id)
                  detail.reload()
                }}
                onMessage={setMessage}
              />
            )}
          </div>
        ) : (
          <div className="flex flex-1 items-center justify-center text-sm text-muted-foreground">
            {overview.error || detail.error || '正在读取…'}
          </div>
        )}
      </div>
    </div>
  )
}
