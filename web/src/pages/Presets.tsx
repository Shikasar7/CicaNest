import { useId, useRef, useState, type FormEvent } from 'react'
import { ArrowDown, ArrowUp, Check, ChevronRight, FileUp, LoaderCircle, Plus, Trash2 } from 'lucide-react'

import { useAction } from '@/components/bots/shared'
import { FirstLoad, StaleNotice } from '@/components/Feedback'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { NativeSelect } from '@/components/ui/native-select'
import { Switch } from '@/components/ui/switch'
import { Textarea } from '@/components/ui/textarea'
import { postBlob, sendJson, type ChatPreset, type PresetItem } from '@/lib/api'
import { ROLE_LABELS, changed, moved, newItem, placeLabel, sameItems, summary } from '@/lib/chat-presets'
import { usePresets } from '@/lib/live'
import { cn } from '@/lib/utils'

const NAME_MAX = 60

/** 聊天预设: SillyTavern-style presets. Import one (or start an empty one), switch its items on and off, reorder
 * and edit them; a companion picks one on the 伙伴 page. */
export function Presets() {
  const presets = usePresets()
  const { busy, error, run } = useAction(presets.reload)
  const picker = useRef<HTMLInputElement>(null)
  const [imported, setImported] = useState<ChatPreset | null>(null)
  const [naming, setNaming] = useState<string | null>(null)
  if (!presets.data) return <FirstLoad error={presets.error} what="聊天预设" />

  const importFile = (file: File | undefined) => {
    if (!file) return
    void run(async () => {
      const view = await postBlob<ChatPreset>(`/api/presets/import?name=${encodeURIComponent(file.name)}`, file)
      setImported(view)
    })
  }
  const create = (event: FormEvent) => {
    event.preventDefault()
    const name = (naming ?? '').trim()
    if (!name) return
    void run(async () => {
      await sendJson('POST', '/api/presets', { name })
      setNaming(null)
    })
  }

  return (
    <div className="flex flex-col gap-4">
      <p className="text-sm text-muted-foreground">
        像酒馆（SillyTavern）那样的聊天预设：一条条提示词，各自开关、排顺序，按列表顺序发，或者插进聊天记录里（按深度）。可以导入酒馆导出的预设
        JSON。在「伙伴」页编辑伙伴时选一个，她的私聊和群聊就照预设组装发给模型的内容；不选就和以前一样。
        nest 的人设、聊天规则和语气放在预设的「角色描述」位置，记忆放在「世界书（前）」，聊天记录放在「聊天记录」；表情包、SKIP
        这些要求仍跟在最后一条新消息后面，所以这些功能照常能用。
      </p>
      <StaleNotice error={presets.error} />
      <input
        ref={picker}
        type="file"
        accept=".json,application/json"
        className="hidden"
        onChange={(e) => {
          importFile(e.target.files?.[0])
          e.target.value = '' // the same file again still counts as a change
        }}
      />
      <div className="flex flex-wrap items-center gap-2">
        <Button type="button" size="sm" disabled={busy} onClick={() => picker.current?.click()}>
          {busy ? <LoaderCircle className="animate-spin" /> : <FileUp />}
          导入酒馆预设
        </Button>
        {naming === null ? (
          <Button type="button" size="sm" variant="outline" disabled={busy} onClick={() => setNaming('')}>
            <Plus />
            新建空预设
          </Button>
        ) : (
          <form onSubmit={create} className="flex flex-wrap items-center gap-2">
            <Input
              aria-label="新预设的名字"
              className="w-48"
              autoFocus
              value={naming}
              maxLength={NAME_MAX}
              placeholder="名字"
              onChange={(e) => setNaming(e.target.value)}
            />
            <Button type="submit" size="sm" disabled={busy || !naming.trim()}>
              建好
            </Button>
            <Button type="button" size="sm" variant="ghost" onClick={() => setNaming(null)}>
              取消
            </Button>
          </form>
        )}
      </div>
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
      {imported && (
        <div role="status" className="space-y-1 rounded-lg border bg-muted/40 px-3 py-2 text-sm">
          <p>
            导入了「{imported.name}」：{imported.items.length} 条，开着 {summary(imported.items).on} 条。
            {imported.notes.length > 0 ? '有些地方和酒馆不一样：' : '全部都能照酒馆的方式用。'}
          </p>
          {imported.notes.length > 0 && (
            <ul className="list-disc pl-5 text-xs text-muted-foreground">
              {imported.notes.map((note) => (
                <li key={note}>{note}</li>
              ))}
            </ul>
          )}
          <Button type="button" size="sm" variant="ghost" onClick={() => setImported(null)}>
            知道了
          </Button>
        </div>
      )}
      {presets.data.length === 0 && <p className="text-sm text-muted-foreground">还没有预设。</p>}
      {presets.data.map((preset) => (
        <PresetCard key={preset.id} preset={preset} reload={presets.reload} />
      ))}
    </div>
  )
}

function PresetCard({ preset, reload }: { preset: ChatPreset; reload: () => void }) {
  const [open, setOpen] = useState(false)
  const [items, setItems] = useState(preset.items)
  const [name, setName] = useState(preset.name)
  const [openItem, setOpenItem] = useState<number | null>(null)
  const { busy, error, run } = useAction(reload)
  const id = useId()
  // A save elsewhere replaces what is shown, unless there are unsaved edits.
  const [seen, setSeen] = useState(preset)
  if (seen !== preset) {
    if (sameItems(items, seen.items) && name === seen.name) {
      setItems(preset.items)
      setName(preset.name)
    }
    setSeen(preset)
  }
  const dirty = !sameItems(items, preset.items) || name.trim() !== preset.name
  const counts = summary(items)
  const users = preset.used_by.map((u) => u.bot)

  const save = () =>
    void run(() =>
      sendJson('PATCH', `/api/presets/${preset.id}`, {
        ...(name.trim() !== preset.name ? { name: name.trim() } : {}),
        ...(sameItems(items, preset.items) ? {} : { items }),
      }),
    )

  return (
    <section className="space-y-3 rounded-2xl border bg-card p-5" aria-labelledby={`${id}-title`}>
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          className="flex items-center gap-1 text-left font-medium"
          aria-expanded={open}
          onClick={() => setOpen((v) => !v)}
        >
          <ChevronRight className={cn('size-4 transition-transform', open && 'rotate-90')} />
          <span id={`${id}-title`} className="break-all">
            {preset.name}
          </span>
        </button>
        <span className="text-xs text-muted-foreground">
          {counts.on}/{counts.total} 条开着
          {users.length ? ` · ${users.join('、')}在用` : ' · 还没有伙伴在用'}
        </span>
        <Button
          type="button"
          size="sm"
          variant="ghost"
          className="ml-auto text-destructive hover:bg-destructive/10 hover:text-destructive"
          disabled={busy || users.length > 0}
          title={users.length ? '还有伙伴在用，先给她们换掉再删' : undefined}
          onClick={() => {
            if (window.confirm(`删掉预设「${preset.name}」？`))
              void run(() => sendJson('DELETE', `/api/presets/${preset.id}`))
          }}
        >
          <Trash2 />
          删除
        </Button>
      </div>
      {open && (
        <>
          <div className="max-w-sm space-y-1">
            <Label htmlFor={`${id}-name`} className="text-xs text-muted-foreground">
              名字
            </Label>
            <Input id={`${id}-name`} value={name} maxLength={NAME_MAX} onChange={(e) => setName(e.target.value)} />
          </div>
          {preset.notes.length > 0 && (
            <details className="rounded-lg border bg-muted/40 px-3 py-2 text-xs text-muted-foreground">
              <summary className="cursor-pointer">导入时和酒馆不一样的地方（{preset.notes.length} 条）</summary>
              <ul className="mt-1 list-disc pl-5">
                {preset.notes.map((note) => (
                  <li key={note}>{note}</li>
                ))}
              </ul>
            </details>
          )}
          <ol className="space-y-1.5" aria-label={`「${preset.name}」的条目，按发送顺序`}>
            {items.map((item, at) => (
              <ItemRow
                key={item.identifier}
                item={item}
                first={at === 0}
                last={at === items.length - 1}
                open={openItem === at}
                onOpen={() => setOpenItem(openItem === at ? null : at)}
                onChange={(change) => setItems(changed(items, at, change))}
                onMove={(step) => {
                  setItems(moved(items, at, at + step))
                  if (openItem === at) setOpenItem(at + step)
                }}
                onRemove={() => {
                  setItems(items.filter((_, i) => i !== at))
                  setOpenItem(null)
                }}
              />
            ))}
          </ol>
          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={() => {
                setItems([...items, newItem(items)])
                setOpenItem(items.length)
              }}
            >
              <Plus />
              加一条
            </Button>
            <Button type="button" size="sm" disabled={busy || !dirty || !name.trim()} onClick={save}>
              {busy ? <LoaderCircle className="animate-spin" /> : <Check />}
              保存
            </Button>
            {dirty && (
              <Button
                type="button"
                size="sm"
                variant="ghost"
                onClick={() => {
                  setItems(preset.items)
                  setName(preset.name)
                }}
              >
                撤销修改
              </Button>
            )}
          </div>
          {error && (
            <p role="alert" className="text-xs text-destructive">
              {error}
            </p>
          )}
        </>
      )}
    </section>
  )
}

function ItemRow({
  item,
  first,
  last,
  open,
  onOpen,
  onChange,
  onMove,
  onRemove,
}: {
  item: PresetItem
  first: boolean
  last: boolean
  open: boolean
  onOpen: () => void
  onChange: (change: Partial<PresetItem>) => void
  onMove: (step: number) => void
  onRemove: () => void
}) {
  const id = useId()
  return (
    <li className={cn('rounded-lg border px-3 py-2', !item.enabled && 'opacity-60')}>
      <div className="flex flex-wrap items-center gap-2">
        <Switch
          checked={item.enabled}
          aria-label={`${item.name}：${item.enabled ? '开着' : '关着'}`}
          onCheckedChange={(on) => onChange({ enabled: on })}
        />
        <button type="button" className="min-w-0 flex-1 text-left" aria-expanded={open} onClick={onOpen}>
          <span className="text-sm font-medium break-all">{item.name}</span>
          <span className="block text-xs text-muted-foreground">
            {item.marker ? '占位' : ROLE_LABELS[item.role]} · {placeLabel(item)}
            {!item.marker && item.content ? ` · ${item.content.length} 字` : ''}
          </span>
        </button>
        <Button type="button" size="icon-sm" variant="ghost" aria-label="上移" disabled={first} onClick={() => onMove(-1)}>
          <ArrowUp />
        </Button>
        <Button type="button" size="icon-sm" variant="ghost" aria-label="下移" disabled={last} onClick={() => onMove(1)}>
          <ArrowDown />
        </Button>
      </div>
      {open && (
        <div className="mt-3 space-y-3">
          <div className="flex flex-wrap gap-3">
            <div className="min-w-40 flex-1 space-y-1">
              <Label htmlFor={`${id}-name`} className="text-xs text-muted-foreground">
                名字
              </Label>
              <Input id={`${id}-name`} value={item.name} maxLength={NAME_MAX} onChange={(e) => onChange({ name: e.target.value })} />
            </div>
            {!item.marker && (
              <>
                <div className="space-y-1">
                  <Label htmlFor={`${id}-role`} className="text-xs text-muted-foreground">
                    角色
                  </Label>
                  <NativeSelect
                    id={`${id}-role`}
                    className="block"
                    value={item.role}
                    onChange={(e) => onChange({ role: e.target.value as PresetItem['role'] })}
                  >
                    {Object.entries(ROLE_LABELS).map(([value, label]) => (
                      <option key={value} value={value}>
                        {label}
                      </option>
                    ))}
                  </NativeSelect>
                </div>
                <div className="space-y-1">
                  <Label htmlFor={`${id}-position`} className="text-xs text-muted-foreground">
                    位置
                  </Label>
                  <NativeSelect
                    id={`${id}-position`}
                    className="block"
                    value={item.position}
                    onChange={(e) => onChange({ position: e.target.value as PresetItem['position'] })}
                  >
                    <option value="list">按列表顺序</option>
                    <option value="chat">插进聊天记录（按深度）</option>
                  </NativeSelect>
                </div>
                {item.position === 'chat' && (
                  <>
                    <NumberBox id={`${id}-depth`} label="深度" value={item.depth} min={0} onChange={(depth) => onChange({ depth })} />
                    <NumberBox id={`${id}-order`} label="同深度里的顺序" value={item.order} onChange={(order) => onChange({ order })} />
                  </>
                )}
              </>
            )}
          </div>
          {item.marker ? (
            <p className="text-xs text-muted-foreground">这是占位条目，内容由 nest 填：{placeLabel(item)}。</p>
          ) : (
            <div className="space-y-1">
              <Label htmlFor={`${id}-content`} className="text-xs text-muted-foreground">
                内容（可以用 {'{{char}}'}、{'{{user}}'}、{'{{time}}'} 这些酒馆的宏）
              </Label>
              <Textarea
                id={`${id}-content`}
                rows={8}
                value={item.content}
                onChange={(e) => onChange({ content: e.target.value })}
              />
            </div>
          )}
          <Button
            type="button"
            size="sm"
            variant="ghost"
            className="text-destructive hover:bg-destructive/10 hover:text-destructive"
            onClick={onRemove}
          >
            <Trash2 />
            去掉这条
          </Button>
        </div>
      )}
    </li>
  )
}

function NumberBox({
  id,
  label,
  value,
  min,
  onChange,
}: {
  id: string
  label: string
  value: number
  min?: number
  onChange: (value: number) => void
}) {
  return (
    <div className="space-y-1">
      <Label htmlFor={id} className="text-xs text-muted-foreground">
        {label}
      </Label>
      <Input
        id={id}
        type="number"
        className="w-24"
        value={value}
        min={min}
        step={1}
        onChange={(e) => {
          const next = Number(e.target.value)
          if (Number.isInteger(next)) onChange(next)
        }}
      />
    </div>
  )
}
