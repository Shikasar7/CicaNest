import { useId, useRef, useState, type ReactNode } from 'react'
import { Brush, FileUp, LoaderCircle, Stethoscope, Trash2 } from 'lucide-react'

import { useAction } from '@/components/bots/shared'
import { FirstLoad, StaleNotice } from '@/components/Feedback'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { NativeSelect } from '@/components/ui/native-select'
import { sendJson } from '@/lib/api'
import { useLiveData } from '@/lib/live-data'

type Painter = { id: string; label: string; ready: boolean; why: string; references: boolean }
type Use = { id: string; label: string; likeness: boolean; chosen: string }
type ModelChoice = { id: string; model: string }
type WorkflowInfo = { name: string; references: boolean; nodes: number }
type PaintingView = {
  settings: {
    default: string
    uses: Record<string, string>
    codex_provider: string
    openai_provider: string
    openai_model: string
    openai_edit_model: string
    gemini_provider: string
    gemini_model: string
    comfy_url: string
    comfy_negative: string
    workflows: WorkflowInfo[]
  }
  painters: Painter[]
  uses: Use[]
  models: { codex: ModelChoice[]; openai: ModelChoice[]; gemini: ModelChoice[] }
  codex_now: string
  try_prompt: string
}
type Patch = (body: Record<string, unknown>) => Promise<boolean>

const USE_HINT: Record<string, string> = {
  sticker: '表情包页画的单张，和表情包套装里的每一格。照她的头像画。',
  picture: '聊天里她给你画的图。画到她自己时照她的头像画。',
  game: '你画我猜里她画、你猜。不照谁画，挑快的、便宜的就行。',
  pet: '桌宠的各个姿势（还在做）。照她的头像画，几张要像同一个人。',
}

/** A text setting saved when it loses focus. */
function TextField({
  label,
  value,
  placeholder,
  wide,
  save,
}: {
  label: string
  value: string
  placeholder?: string
  wide?: boolean
  save: (next: string) => void
}) {
  const [draft, setDraft] = useState(value)
  const id = useId()
  return (
    <div className="space-y-1">
      <Label htmlFor={id}>{label}</Label>
      <Input
        id={id}
        className={wide ? 'w-full max-w-xl' : 'w-72'}
        placeholder={placeholder}
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={() => {
          if (draft.trim() !== value) save(draft.trim())
        }}
      />
    </div>
  )
}

/** 检查 (free) and 画一张试试 (one picture of quota, asked first), and what came of them. */
function Trial({ painter, prompt }: { painter: Painter; prompt: string }) {
  const [checking, setChecking] = useState(false)
  const [asking, setAsking] = useState(false)
  const [drawing, setDrawing] = useState(false)
  const [said, setSaid] = useState<{ ok: boolean; text: string } | null>(null)
  const [drawn, setDrawn] = useState<{ picture: string; note: string; seconds: number } | null>(null)

  const check = async () => {
    setChecking(true)
    setSaid(null)
    try {
      setSaid(await sendJson<{ ok: boolean; text: string }>('POST', '/api/painting/check', { painter: painter.id }))
    } catch (e) {
      setSaid({ ok: false, text: (e as Error).message })
    } finally {
      setChecking(false)
    }
  }
  const draw = async () => {
    setAsking(false)
    setDrawing(true)
    setSaid(null)
    setDrawn(null)
    try {
      const answer = await sendJson<{ ok: boolean; text?: string; picture?: string; note?: string; seconds?: number }>(
        'POST',
        '/api/painting/try',
        { painter: painter.id, prompt },
      )
      if (answer.ok && answer.picture) {
        setDrawn({ picture: answer.picture, note: answer.note ?? '', seconds: answer.seconds ?? 0 })
      } else setSaid({ ok: false, text: answer.text ?? '没画成' })
    } catch (e) {
      setSaid({ ok: false, text: (e as Error).message })
    } finally {
      setDrawing(false)
    }
  }

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" variant="outline" disabled={!painter.ready || checking} onClick={() => void check()}>
          {checking ? <LoaderCircle className="animate-spin" /> : <Stethoscope />}
          检查
        </Button>
        {asking ? (
          <span className="flex flex-wrap items-center gap-2 text-sm">
            会真的画一张，花一次这个画法的额度。
            <Button size="sm" onClick={() => void draw()}>
              画吧
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setAsking(false)}>
              算了
            </Button>
          </span>
        ) : (
          <Button size="sm" variant="outline" disabled={!painter.ready || drawing} onClick={() => setAsking(true)}>
            {drawing ? <LoaderCircle className="animate-spin" /> : <Brush />}
            {drawing ? '正在画，可能要一两分钟' : '画一张试试'}
          </Button>
        )}
      </div>
      {!painter.ready && painter.why && <p className="text-xs text-muted-foreground">还不能用：{painter.why}</p>}
      {said && (
        <p role={said.ok ? undefined : 'alert'} className={said.ok ? 'text-sm text-ok' : 'text-sm text-destructive'}>
          {said.text}
        </p>
      )}
      {drawn && (
        <figure className="space-y-1">
          <img src={drawn.picture} alt="试画的图" className="max-h-72 rounded-xl border" />
          <figcaption className="text-xs text-muted-foreground">
            画了 {drawn.seconds} 秒{drawn.note && `。${drawn.note}`}
          </figcaption>
        </figure>
      )}
    </div>
  )
}

function Card({
  title,
  status,
  children,
}: {
  title: string
  status?: Painter
  children: ReactNode
}) {
  return (
    <section className="space-y-3 rounded-2xl border bg-card p-5">
      <h2 className="flex items-center gap-2 text-base font-semibold tracking-tight">
        {title}
        {status && (
          <span className={status.ready ? 'text-xs font-normal text-ok' : 'text-xs font-normal text-muted-foreground'}>
            {status.ready ? '可以用' : '还没设好'}
          </span>
        )}
      </h2>
      {children}
    </section>
  )
}

function ModelPick({
  label,
  value,
  choices,
  empty,
  save,
}: {
  label: string
  value: string
  choices: ModelChoice[]
  empty: string
  save: (next: string) => void
}) {
  const id = useId()
  return (
    <div className="space-y-1">
      <Label htmlFor={id}>{label}</Label>
      <NativeSelect id={id} className="max-w-72" value={value} onChange={(e) => save(e.target.value)}>
        <option value="">{empty}</option>
        {choices.map((c) => (
          <option key={c.id} value={c.id}>
            {c.id}（{c.model}）
          </option>
        ))}
      </NativeSelect>
    </div>
  )
}

/** ComfyUI: its address, a negative prompt, and the imported workflows (each one its own 画法). */
function ComfyCard({ view, patch, reload }: { view: PaintingView; patch: Patch; reload: () => void }) {
  const picker = useRef<HTMLInputElement>(null)
  const { busy, error, run } = useAction(reload)
  const painters = Object.fromEntries(view.painters.map((p) => [p.id, p]))
  const add = async (file: File) => {
    const name = file.name.replace(/\.json$/i, '').replace(/[-_]?api$/i, '').slice(0, 40) || '工作流'
    await run(async () => {
      let graph: unknown
      try {
        graph = JSON.parse(await file.text())
      } catch {
        throw new Error(`${file.name} 不是 JSON`)
      }
      await sendJson('POST', '/api/painting/workflows', { name, graph })
    })
  }
  return (
    <Card title="ComfyUI">
      <p className="text-sm text-muted-foreground">
        用自己电脑上的 ComfyUI 跑工作流画。在 ComfyUI 里把正向提示词写成 <code>%prompt%</code>，要照头像画就把 LoadImage
        的图片写成 <code>%char_avatar%</code>；宽高可以写 <code>%width%</code> <code>%height%</code>，种子写{' '}
        <code>%seed%</code>，反向提示词写 <code>%negative_prompt%</code>。然后用「导出（API）」导出 JSON，在这里导入。nest
        和 ComfyUI 不在同一台电脑上时，ComfyUI 要加 <code>--listen</code> 启动，地址填那台电脑的局域网地址。
      </p>
      <div className="flex flex-wrap gap-4">
        <TextField
          label="地址"
          value={view.settings.comfy_url}
          placeholder="http://127.0.0.1:8188"
          save={(next) => void patch({ comfy_url: next })}
        />
        <TextField
          label="反向提示词（工作流里有 %negative_prompt% 才用）"
          value={view.settings.comfy_negative}
          placeholder="lowres, watermark, text"
          wide
          save={(next) => void patch({ comfy_negative: next })}
        />
      </div>
      <div className="space-y-3">
        {view.settings.workflows.length === 0 && <p className="text-sm text-muted-foreground">还没导入工作流</p>}
        {view.settings.workflows.map((w) => {
          const painter = painters[`comfyui:${w.name}`]
          return (
            <div key={w.name} className="space-y-2 rounded-xl border p-3">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium">{w.name}</span>
                <span className="text-xs text-muted-foreground">
                  {w.nodes} 个节点，{w.references ? '能照头像画' : '不照头像画'}
                </span>
                <Button
                  size="sm"
                  variant="ghost"
                  className="ml-auto"
                  aria-label={`删掉工作流「${w.name}」`}
                  disabled={busy}
                  onClick={() => void run(() => sendJson('DELETE', `/api/painting/workflows/${encodeURIComponent(w.name)}`))}
                >
                  <Trash2 />
                </Button>
              </div>
              {painter && <Trial painter={painter} prompt={view.try_prompt} />}
            </div>
          )
        })}
      </div>
      <input
        ref={picker}
        type="file"
        accept="application/json,.json"
        hidden
        aria-label="选择工作流 JSON"
        onChange={(e) => {
          const file = e.target.files?.[0]
          e.target.value = ''
          if (file) void add(file)
        }}
      />
      <Button size="sm" variant="outline" disabled={busy} onClick={() => picker.current?.click()}>
        {busy ? <LoaderCircle className="animate-spin" /> : <FileUp />}
        导入工作流
      </Button>
      <p className="text-xs text-muted-foreground">同名的会替换。名字取文件名，导入后每个工作流都是一种画法。</p>
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
    </Card>
  )
}

/** 画图: which way nest draws, for each thing it draws. */
export function Painting() {
  const list = useLiveData<PaintingView>('/api/painting', [])
  const { error, run } = useAction(list.reload)

  if (list.missing && !list.data) {
    return (
      <p className="rounded-xl border border-warn/40 bg-warn/10 px-4 py-3 text-sm">
        正在运行的 nest 版本还没有这一页。重启 nest 后再打开。
      </p>
    )
  }
  if (!list.data) return <FirstLoad error={list.error} what="画图设置" />
  const view = list.data
  const patch: Patch = (body) => run(() => sendJson('PATCH', '/api/painting', body))
  const painters = Object.fromEntries(view.painters.map((p) => [p.id, p]))
  const current = painters[view.settings.default]
  const option = (p: Painter) => (
    <option key={p.id} value={p.id}>
      {p.label}
      {p.ready ? '' : '（还没设好）'}
    </option>
  )

  return (
    <div className="flex flex-col gap-4">
      <p className="text-sm text-muted-foreground">
        表情包、她给你画的图、你画我猜、桌宠都从这里画。选一种默认的画法；哪种用途想换一种，在下面单独选。OpenAI 兼容和
        Gemini 用「模型」页已经加好的那一项（地址、密钥、代理都用它的），这里只填画图模型的名字。
      </p>
      <StaleNotice error={list.error} />
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}

      <Card title="怎么画">
        <div className="space-y-1">
          <Label htmlFor="painting-default">默认画法</Label>
          <NativeSelect
            id="painting-default"
            className="max-w-80"
            value={view.settings.default}
            onChange={(e) => void patch({ default: e.target.value })}
          >
            {view.painters.map(option)}
          </NativeSelect>
          {current && !current.ready && <p className="text-xs text-warn">现在画不了：{current.why}</p>}
        </div>
        <ul className="divide-y">
          {view.uses.map((use) => {
            const chosen = painters[use.chosen || view.settings.default]
            return (
              <li key={use.id} className="flex flex-wrap items-center gap-x-4 gap-y-1 py-2.5">
                <div className="min-w-40 flex-1">
                  <p className="text-sm font-medium">{use.label}</p>
                  <p className="text-xs text-muted-foreground">{USE_HINT[use.id]}</p>
                </div>
                <div className="space-y-1">
                  <NativeSelect
                    aria-label={`${use.label}用哪种画法`}
                    className="max-w-72"
                    value={use.chosen}
                    onChange={(e) => void patch({ uses: { [use.id]: e.target.value } })}
                  >
                    <option value="">跟默认一样（{current?.label ?? view.settings.default}）</option>
                    {view.painters.map(option)}
                  </NativeSelect>
                  {use.likeness && chosen && !chosen.references && (
                    <p className="text-xs text-warn">这个画法不能照头像画，画出来可能不像她</p>
                  )}
                </div>
              </li>
            )
          })}
        </ul>
      </Card>

      <Card title="Codex（ChatGPT 订阅）" status={painters.codex}>
        <p className="text-sm text-muted-foreground">用 ChatGPT 订阅画，画得像，一张一分钟左右，花订阅的额度。</p>
        <ModelPick
          label="用哪个 Codex 模型"
          value={view.settings.codex_provider}
          choices={view.models.codex}
          empty={view.codex_now ? `自动：第一个（现在是 ${view.codex_now}）` : '自动：第一个（还没有）'}
          save={(next) => void patch({ codex_provider: next })}
        />
        <Trial painter={painters.codex} prompt={view.try_prompt} />
      </Card>

      <Card title="OpenAI 兼容" status={painters.openai}>
        <p className="text-sm text-muted-foreground">
          有 /images/generations 的服务：OpenAI 的 gpt-image-1、grok2api 的 grok-imagine、各种中转站。照头像画时走
          /images/edits，服务不支持就不带头像画，图下面会说一句。OpenRouter 的地址会自动改走聊天接口。
        </p>
        <div className="flex flex-wrap gap-4">
          <ModelPick
            label="用「模型」页的哪一项"
            value={view.settings.openai_provider}
            choices={view.models.openai}
            empty="选一项"
            save={(next) => void patch({ openai_provider: next })}
          />
          <TextField
            label="画图模型名"
            value={view.settings.openai_model}
            placeholder="gpt-image-1"
            save={(next) => void patch({ openai_model: next })}
          />
          <TextField
            label="照头像改图用的模型（一样就留空）"
            value={view.settings.openai_edit_model}
            placeholder="grok-imagine-image-edit"
            save={(next) => void patch({ openai_edit_model: next })}
          />
        </div>
        <Trial painter={painters.openai} prompt={view.try_prompt} />
      </Card>

      <Card title="Gemini" status={painters.gemini}>
        <p className="text-sm text-muted-foreground">
          Gemini 的画图模型（Nano Banana）。AI Studio 的密钥和 Vertex AI 都行，最多照 3 张参考图画。
        </p>
        <div className="flex flex-wrap gap-4">
          <ModelPick
            label="用「模型」页的哪一项"
            value={view.settings.gemini_provider}
            choices={view.models.gemini}
            empty="选一项"
            save={(next) => void patch({ gemini_provider: next })}
          />
          <TextField
            label="画图模型名"
            value={view.settings.gemini_model}
            placeholder="gemini-2.5-flash-image"
            save={(next) => void patch({ gemini_model: next })}
          />
        </div>
        <Trial painter={painters.gemini} prompt={view.try_prompt} />
      </Card>

      <ComfyCard view={view} patch={patch} reload={list.reload} />

      <p className="text-xs text-muted-foreground">
        「检查」不画图、不花额度；「画一张试试」画的图不会存下来。每个伙伴每天最多给你画 10
        张，表情包和桌宠是你点了才画，不算在里面。
      </p>
    </div>
  )
}
