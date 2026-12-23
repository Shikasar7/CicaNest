export class ApiError extends Error {
  readonly status: number

  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

/** GET a JSON endpoint of the local backend. Auth rides on the same-origin session cookie. */
export function getJson<T>(path: string): Promise<T> {
  return request<T>('GET', path)
}

/** Write to the backend. An empty (or 204) response body resolves to undefined. */
export function sendJson<T>(method: 'POST' | 'PUT' | 'PATCH' | 'DELETE', path: string, body?: unknown): Promise<T> {
  return request<T>(method, path, body)
}

/** POST JSON and get audio back (试听): errors read like every other request's. */
export async function fetchAudio(path: string, body: unknown): Promise<Blob> {
  const response = await fetch(path, {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(body),
  }).catch(() => {
    throw new ApiError(0, '连不上 nest 后台')
  })
  if (response.ok) return response.blob()
  const parsed = (await response.json().catch(() => null)) as { detail?: unknown } | null
  throw new ApiError(response.status, typeof parsed?.detail === 'string' ? parsed.detail : serverError(response.status))
}

/** GET a file's bytes; errors read like every other request's. */
export async function fetchBytes(path: string, signal?: AbortSignal): Promise<Uint8Array<ArrayBuffer>> {
  let response: Response
  try {
    response = await fetch(path, { credentials: 'same-origin', signal })
    if (response.ok) return new Uint8Array(await response.arrayBuffer())
  } catch (e) {
    if (signal?.aborted) throw e
    throw new ApiError(0, '连不上 nest 后台')
  }
  const parsed = (await response.json().catch(() => null)) as { detail?: unknown } | null
  throw new ApiError(response.status, typeof parsed?.detail === 'string' ? parsed.detail : serverError(response.status))
}

/** PUT a file (e.g. a picture) as the raw request body. */
export function sendBlob<T>(path: string, blob: Blob): Promise<T> {
  return request<T>('PUT', path, blob)
}

/** POST a file as the raw request body (an imported 聊天预设). */
export function postBlob<T>(path: string, blob: Blob): Promise<T> {
  return request<T>('POST', path, blob)
}

const serverError = (status: number) => `后台出错了（HTTP ${status}），详情见 data/logs/nest.log`

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  let response: Response
  let text: string
  try {
    response = await fetch(path, {
      method,
      credentials: 'same-origin',
      headers: {
        accept: 'application/json',
        ...(body === undefined
          ? {}
          : { 'content-type': body instanceof Blob ? body.type || 'application/octet-stream' : 'application/json' }),
      },
      body: body === undefined ? undefined : body instanceof Blob ? body : JSON.stringify(body),
    })
    text = await response.text()
  } catch {
    throw new ApiError(0, '连不上 nest 后台')
  }
  let parsed: unknown
  try {
    parsed = text ? JSON.parse(text) : undefined
  } catch {
    throw new ApiError(response.status, serverError(response.status))
  }
  if (!response.ok) {
    // nest's own errors carry one Chinese sentence in `detail`; anything else is not meant for the user.
    const detail = (parsed as { detail?: unknown } | undefined)?.detail
    if (response.status >= 500) {
      const message = serverError(response.status)
      throw new ApiError(response.status, typeof detail === 'string' ? `${detail}。${message}` : message)
    }
    if (parsed === undefined) throw new ApiError(response.status, serverError(response.status))
    throw new ApiError(response.status, typeof detail === 'string' ? detail : '填写的内容不对')
  }
  return parsed as T
}

/** What every DELETE (and the bot/channel PATCH) answers. */
export type Ok = { ok: true }

export type Status = {
  version: string
  started_at: number
  uptime_seconds: number
  schema_version: number
}

/** GET /api/system: the processes nest depends on. */
export type QQContainer = {
  name: string
  /** The container exists. */
  found: boolean
  running: boolean
  /** Docker's word for it (running, exited…). */
  status: string
  /** Why Docker could not be asked. */
  problem: string
  login_url: string
  /** NapCat: the console can show its login QR code (GET /api/system/qq/login). Absent on an older nest. */
  qr_login?: boolean
  /** The QQ number it logs in (its ACCOUNT), "" when it does not say. */
  self_id?: string
  /** NapCat has a 回退密码 (PUT /api/system/qq/password). Absent on an older nest. */
  password_set?: boolean
}

/** GET /api/system/qq/login?container=…: what to show for scanning a NapCat container's login QR code. */
export type QQLoginView = {
  container: string
  self_id: string
  /** The bot account's name in nest, "" when unknown. */
  name: string
  /** The account is connected: nothing to scan. */
  logged_in: boolean
  /** The container runs (nest stops one that waits for a scan nobody makes). Absent on an older nest. */
  running?: boolean
  /** A data: URL of the PNG while QQ waits for a scan, else null. */
  qr: string | null
  detail: string
}

export type SystemView = {
  nest: { version: string; pid: number; started_at: number; uptime_seconds: number; memory_mb: number }
  snowluma: {
    /** "program": a folder nest starts itself (Windows); "docker": a container (Docker). Absent on
     * a nest from before Docker mode, which only knows programs. */
    mode?: 'program' | 'docker'
    /** The QQ containers' names, comma-separated (docker mode: one NapCat per account, or SnowLuma). */
    container?: string
    /** Docker's word for the container (running, exited…), in docker mode. */
    status?: string
    /** Why Docker could not be asked (not installed, not running), in docker mode. */
    problem?: string
    dir: string
    /** program: the folder has SnowLuma; docker: the container exists. */
    configured: boolean
    running: boolean
    pid: number | null
    webui_url: string
  }
  /** clients: QQ programs running here; null in docker mode (they are inside the container).
   * login_url: the container's remote desktop page for scanning the login QR code (docker mode). */
  /** napcat_image: what a new QQ container is made from (docker mode); _default: it is the built-in one. */
  qq: {
    executable: string
    configured: boolean
    clients: number | null
    login_url?: string
    napcat_image?: string
    napcat_image_default?: boolean
  }
  /** Docker mode: each QQ container, with the page to scan its login QR code on. Empty in program mode;
   * absent on a nest from before several containers. */
  containers?: QQContainer[]
  accounts: { id: string; self_id: string; name: string; state: AdapterState; detail: string }[]
  /** The proxy 监控 fetch through when asked to: "" = none. Absent on a nest from before 监控. */
  fetch_proxy?: string
  /** 掉线提醒: the QQ number told when a bot is down that long ("" = off). Absent on an older nest. */
  offline_alert?: { to: string; minutes: number }
}

/** PATCH /api/system/settings. `fetch_proxy`: "" or http(s)://host:port. */
export type SystemSettings = {
  snowluma_mode?: 'program' | 'docker'
  snowluma_dir?: string
  qq_executable?: string
  snowluma_container?: string
  qq_login_url?: string
  napcat_image?: string
  fetch_proxy?: string
  /** Days of history kept (1–365). */
  history_days?: number
  /** Days QQ's pictures, videos and files are kept in the Docker container; 0 = never cleaned. */
  qq_cache_days?: number
  offline_alert_to?: string
  /** 1–120. */
  offline_alert_minutes?: number
}

/** GET /api/system/storage (and POST /api/system/storage/clean): the 「存储」 section. Sizes in bytes. */
export type StorageView = {
  history_days: number
  qq_cache_days: number
  /** SnowLuma runs in Docker: the container's QQ cache is nest's to clean. */
  qq_cache: boolean
  /** `stickers` is absent on a nest from before 表情包. */
  sizes: { database: number; logs: number; qq_cache: number | null; stickers?: number }
  sticker_count?: number
  /** The last cleanup since nest started; null before the first (a minute after start, then daily). */
  last: { at: number; messages: number; records: number; files: number; freed: number; stickers?: number } | null
}

/** GET /api/platforms: a platform nest can run, and the form to add one of its bots. */
export type PlatformField = {
  name: string
  label: string
  /** Goes to .env; only whether it is set ever comes back. */
  secret: boolean
  required: boolean
  default: string
  hint: string
  /** It is the account's id: fixed once the account exists. */
  identity: boolean
}

export type PlatformView = {
  key: string
  label: string
  capabilities: string[]
  fields: PlatformField[]
  /** What a person's id is called and looks like there (a private chat, who gets told things). */
  user_label: string
  user_pattern: string
  user_error: string
  /** A test connects as the bot and would throw it offline: only offered while adding one. */
  probe_kicks: boolean
}

/** POST /api/accounts/test and, for a platform other than QQ, POST /api/accounts/{id}/connection/test. */
export type ConnectionTrial = { ok: boolean; self_id: string; name: string; detail: string }

/** GET /api/accounts/connections: how each account is reached. Secrets are never sent, only whether set. */
export type QQConnection = {
  id: string
  /** Absent on a nest from before other platforms. */
  platform?: string
  /** A platform other than QQ: what its form holds (no secrets), and which secrets are set. */
  fields?: Record<string, string>
  secrets?: Record<string, boolean>
  self_id: string
  name: string
  http_url: string
  ws_url: string
  http_token: boolean
  ws_token: boolean
  state: AdapterState
  detail: string
}

/** Addresses: absent keeps the saved one. Tokens: absent keeps the saved one, "" removes it. */
export type QQConnectionChange = { http_url?: string; ws_url?: string; http_token?: string; ws_token?: string }

/** POST /api/accounts/{id}/connection/test. */
export type ConnectionCheck = { http: { ok: boolean; detail: string }; ws: { ok: boolean; detail: string } }

/** One line of nest's log (GET /api/logs, SSE "log"). */
export type LogLine = { id: number; at: number; level: 'DEBUG' | 'INFO' | 'WARNING' | 'ERROR' | 'CRITICAL'; logger: string; message: string }

export type AdapterState =
  | 'connecting'
  | 'connected'
  | 'reconnecting'
  | 'auth_failed'
  | 'misconfigured'
  | 'offline'
  | 'deaf'
  | 'stopped'

export type AccountStatus = { state: AdapterState; detail: string; since: number }

export type Account = {
  id: string
  platform: string
  self_id: string
  name: string
  enabled: boolean
  status: AccountStatus
}

export type Channel = {
  id: number
  account_id: string
  account_name: string
  kind: 'group' | 'private'
  external_id: string
  name: string
  last_message_at: number | null
  message_count: number
}

export type Message = {
  id: number
  channel_id: number
  external_id: string
  sender_id: string
  sender_name: string
  from_self: boolean
  text: string
  segments: { type: string; data: Record<string, unknown> }[]
  mentions: string[]
  reply_to: string | null
  sent_at: number
  received_at: number
  source: 'live' | 'backfill'
  recalled_at: number | null
  /** 上下文管理: left out of what the companions read (不让她们看到), and when its words were changed (改). */
  hidden_at?: number | null
  edited_at?: number | null
  /** 表情回应 on it (GET /api/channels/{id}/messages has them; a live "message" event does not). */
  reactions?: Reaction[]
}

/** One emoji on a message, with who put it there (`ids`: "desk" is you, nest.core.desk.DESK_PEER). */
export type Reaction = { emoji: string; count: number; names: string[]; ids: string[]; self: boolean }

/** 小游戏: a game with a companion, as GET /api/games/current and the "game" event show it. */
export type GameKind = 'gomoku' | 'reversi' | 'soup' | 'draw'
export type GameStatus = 'playing' | 'won' | 'lost' | 'draw' | 'resigned' | 'left'
export type GameLevel = 'easy' | 'normal' | 'hard'
export type SoupFlavor = 'clear' | 'red' | 'funny'
/** One question of a 海龟汤 and her answer (null while she thinks). */
export type SoupQuestion = {
  q: string
  guess: boolean
  answer: '是' | '不是' | '无关' | '是也不是' | null
  solved: boolean | null
  close?: boolean
  line?: string
  sticker_id?: number
  sticker_label?: string
  at: number
}
export type SoupView = {
  flavor: SoupFlavor
  title: string
  surface: string
  questions: SoupQuestion[]
  hints: string[]
  hints_left: number
  preparing: boolean
  error: string
  /** Only once it is over. */
  bottom?: string
  keys?: string[]
}
/** 你画我猜: one time you handed the drawing over, and what she guessed (null while she looks). */
export type DrawGuess = {
  n: number
  guess: string | null
  right: boolean
  line?: string
  sticker_id?: number
  sticker_label?: string
  at: number
}
export type DrawView = {
  /** you: you draw and she guesses; her: she draws and you guess. */
  mode: 'you' | 'her'
  /** What you draw (she does not know it); when she draws, '' until it is over. */
  word: string
  /** A word of your own, not one from the list. */
  own: boolean
  guesses: DrawGuess[]
  tries_left: number
  looking: boolean
  /** She is drawing (about a minute); painted: her picture is ready (/api/games/{id}/sketches/0). */
  painting: boolean
  painted: boolean
  hints: string[]
  hints_left: number
  /** Her word when it is over (she drew). */
  line: string
  line_sticker: { id: number; label: string } | null
  error: string
}
export type GameView = {
  id: number
  bot_id: string
  kind: GameKind
  level: GameLevel
  /** won / lost: from your side. 海龟汤: won = you solved it, resigned = you gave up. */
  status: GameStatus
  turn: 'you' | 'her' | null
  /** Her move coming, her puzzle being written, or her answer to your question. */
  thinking: boolean
  undos: number
  record: { won: number; lost: number; draw: number }
  created_at: number
  /** Which of two views of the same game is newer (with thinking: false winning a tie). */
  updated_at: number
  // Board games:
  size?: number
  /** In order, black first: [x, y] with y from the top; a pass (黑白棋) is [-1, -1]. */
  moves?: [number, number][]
  /** Row by row: 0 empty, 1 black, 2 white. */
  board?: number[][]
  /** 1 black (she began), 2 white. */
  her_color?: 1 | 2
  win?: [number, number][]
  /** 黑白棋: discs of each colour ("1", "2"). */
  score?: Record<string, number> | null
  /** 黑白棋: where you may play now. */
  options?: [number, number][]
  // 海龟汤:
  soup?: SoupView
  // 你画我猜 (won: she guessed it; lost: three wrong guesses; resigned: you told her):
  draw?: DrawView
}

export type Activity = 'mentions' | 'occasional' | 'active'
export type BotMode = 'observe' | 'live' | 'paused'

export type ProviderHealth = {
  id: string
  kind: string
  model: string
  /** Searches the web when answering; absent on an older nest (then only Codex can). */
  can_search?: boolean
  available: boolean
  retry_in: number
  consecutive_failures: number
  last_error: string
  last_ok_at: number | null
}

export type SpeechServiceId = 'fish' | 'minimax' | 'openai'

export type SpeechService = {
  id: SpeechServiceId
  label: string
  key_set: boolean
  key_from_env: boolean
  ready: boolean
  /** The service's system voices, when known for the chosen model. */
  known: SpeechVoice[]
}

export type SpeechVoice = { id: string; name: string }

export type SpeechSettings = {
  fish_model: string
  minimax_model: string
  minimax_region: 'cn' | 'intl'
  openai_url: string
  openai_model: string
  proxy: string
  hourly_per_bot: number
  group_gap: number
  max_chars: number
  /** 音色库: the voices written down for each service. */
  library: Partial<Record<SpeechServiceId, SpeechVoice[]>>
  /** 音量: "<service>:<voice id>" -> dB louder than the service makes it (absent: as made). */
  volumes?: Record<string, number>
}

/** GET /api/speech. */
export type SpeechView = {
  settings: SpeechSettings
  services: SpeechService[]
  fish_models: string[]
  minimax_models: string[]
}

export type BotChannel = {
  channel_id: number
  /** "private": a private chat with one person (group_id is their id there); absent on an older nest. */
  kind?: 'group' | 'private'
  group_id: string
  name: string
  enabled: boolean
  activity: Activity
  persona_name: string
  persona: string
  /** The persona assigned in this group; null = none (the default 你是群里的{name}。). */
  persona_id: number | null
  cooldown_seconds: number
  /** 发表情; absent on a nest from before 表情包. */
  sticker_mode?: StickerMode
  voice_mode?: StickerMode
  /** 语音频率: percent of the replies the model did not mark that are spoken anyway. */
  voice_rate?: number
  /** 一次最多发: messages one reply may come as, a sticker included. */
  reply_lines?: number
  /** 分条频率: percent of the replies that may come as several messages. */
  split_rate?: number
  /** 用黑话; absent on a nest from before 黑话. */
  use_slang?: boolean
  /** 答题: called with a real question, the bot answers it properly (searching the web first when its
   * model can); absent on a nest from before 答题. */
  answer_questions?: boolean
  /** 语气 keys (GET /api/tones): for 答题, and for everyday chat; absent on a nest from before them. */
  answer_tone?: string
  chat_tone?: string
  /** 问题记录官 (groups only, one bot per group); absent on a nest from before 问题记录. */
  recorder?: boolean
  /** 进群欢迎 (groups whose platform reports joins): this bot may be the one that welcomes; spoken when it
   * can (welcome_voice) or as text, about welcome_delay seconds after the join, then welcome_note if set.
   * Absent on a nest from before these settings. */
  welcome?: boolean
  welcome_voice?: boolean
  welcome_delay?: number
  welcome_note?: string
  /** 生日祝福 (groups whose platform shows birthdays): this bot may be the one that wishes a member a happy
   * birthday on the day. Absent on a nest from before it. */
  birthday?: boolean
  /** 长期记忆: this bot remembers people here and is told it when they talk. Absent on an older nest. */
  remember?: boolean
  /** 冷场时主动开口 (groups of a platform): after `opener_quiet` minutes of silence she may start talking
   * (small talk, a grumble, being cute, a little game), at most `opener_daily` times a day. Absent on an
   * older nest. */
  opener?: boolean
  opener_quiet?: number
  opener_daily?: number
}

/** One item of a 聊天预设 (SillyTavern's prompt): sent in the list's order (position "list") or inside the
 * chat `depth` messages from its end ("chat"). A marker is a place nest fills (see MARKERS in
 * lib/chat-presets). */
export type PresetItem = {
  identifier: string
  name: string
  role: 'system' | 'user' | 'assistant'
  content: string
  enabled: boolean
  marker: boolean
  position: 'list' | 'chat'
  depth: number
  order: number
  /** Kinds of generation it is sent for; empty: all. nest only writes normal replies. */
  triggers: string[]
}

/** A 聊天预设 (GET /api/presets): its items in order, what its import could not carry over, who uses it. */
export type ChatPreset = {
  id: number
  name: string
  items: PresetItem[]
  notes: string[]
  created_at: number
  updated_at: number
  used_by: { bot_id: string; bot: string }[]
}

/** A 语气 (GET /api/tones): built-in ones can be rewritten and reset, added ones deleted when unused. */
export type Tone = {
  key: string
  label: string
  manner: string
  builtin: boolean
  /** A built-in one that differs from how it shipped. */
  edited: boolean
  used_by: { bot: string; channel: string; as: 'answer' | 'chat' }[]
}

/** Whether a bot sends 表情包 in a group: "trial" records what it would have sent, never sends it. */
export type StickerMode = 'off' | 'trial' | 'on'

export type Outcome = 'would_reply' | 'replied' | 'skipped' | 'suppressed' | 'failed'

export type Bot = {
  id: string
  /** 发语音: "<service>:<voice id>"; absent on a nest from before it. */
  voice?: string
  name: string
  self_id: string
  /** "qq", "discord", "telegram", "slack", "wecom", "qqbot"; absent on a nest from before other platforms, which has only QQ. */
  platform?: string
  /** What its platform can do (GET /api/platforms); absent like `platform`: everything. */
  capabilities?: string[]
  aliases: string[]
  mode: BotMode
  /** The configured model; set while `provider` is null means that model failed to load. */
  provider_id: string | null
  provider: ProviderHealth | null
  /** 备用模型: speaks when `provider_id` is out of quota or down. */
  backup_provider_id?: string | null
  /** 做事模型: her background tasks and routines run on it; null = her own model. */
  task_provider_id?: string | null
  /** 每小时最多说几次, all her places together; absent on a nest from before it could be set. */
  hourly_limit?: number
  /** 聊天预设 (GET /api/presets) her chats are laid out by; null: none. Absent on a nest from before them. */
  chat_preset_id?: number | null
  today: Partial<Record<Outcome, number>>
  /** Last time another program spoke as this bot's account (unix seconds), if seen. */
  foreign_at: number | null
  /** The bot's latest line, sent or would-have-been, however long ago; absent on an older nest. */
  last_line?: Decision | null
  channels: BotChannel[]
  /** 人设方案, by name; absent on an older nest. */
  persona_sets?: PersonaSet[]
}

/** 人设方案: the persona a bot used in each of its places when the set was saved (only places it still has;
 * persona_id null: 不用人设). current: every such place uses that persona now (and the bot has the set's name).
 * identity: who the bot was when the set was saved, put back when switching; null for sets saved before
 * sets kept it. */
export type PersonaSet = {
  id: number
  name: string
  items: { channel_id: number; persona_id: number | null }[]
  current: boolean
  identity: PersonaSetIdentity | null
}

/** The name (QQ nickname too), aliases, voice and model a 人设方案 gives the bot, and whether it has a
 * profile picture (QQ avatar) to put on; updated_at versions that picture's URL. */
export type PersonaSetIdentity = {
  name: string
  aliases: string[]
  voice: string
  provider_id: string | null
  avatar: boolean
  updated_at: number
}

/** What switching to a 人设方案 did; problems: what could not be done to the account's profile. */
export type PersonaSetSwitched = { changed: number; renamed: boolean; problems: string[] }

/** Where a bot's console picture comes from: its QQ avatar or one the user uploaded. */
export type AvatarSource = 'qq' | 'custom'

/** GET /api/avatars entry: the picture shown (null: the brush character) and when each stored one changed
 * (unix seconds; null: none stored). */
export type AvatarView = { chosen: AvatarSource | null; qq: number | null; custom: number | null }

export const avatarPath = (botId: string) => `/api/bots/${encodeURIComponent(botId)}/avatar`

/** A stored picture's address. Pictures are cached for good, so a new one must be a new URL: the version. */
export const avatarUrl = (botId: string, source: AvatarSource, version: number) =>
  `${avatarPath(botId)}/${source}?v=${version}`

export type Decision = {
  id: number
  bot_id: string
  bot_name: string
  channel_id: number
  trigger_id: number | null
  trigger: 'mention' | 'chime_in' | 'source' | 'welcome' | 'birthday' | 'opener'
  outcome: Outcome
  reason: string
  reply: string | null
  quote: boolean
  regenerated: boolean
  created_at: number
  trigger_sender: string | null
  trigger_text: string | null
  /** The 表情包 the reply carried (absent on older decisions). */
  sticker_id?: number | null
  /** "sent" | "trial" (would have sent) | "failed" | "unknown"; null: no sticker went out. */
  sticker_state?: 'sent' | 'trial' | 'failed' | 'unknown' | null
  /** 黑话 explained in the prompt. */
  slang_terms?: string[]
}

export type Group = {
  key: string
  kind: 'group' | 'private'
  external_id: string
  name: string
  last_message_at: number | null
  channels: { channel_id: number; account_id: string; account_name: string; message_count: number }[]
}

export type Timeline = {
  viewer: string
  viewer_channel_id: number
  channel_ids: number[]
  messages: Message[]
  decisions: Decision[]
  /** 上下文管理: the 新话题's first message (null: they read all of it), the oldest message still in their
   * context window, and a private chat's note of older talk. */
  topic_from: number | null
  topic_at: number | null
  window_from: number | null
  window_at: number | null
  note: string
}

/** PATCH /api/messages/{id}: the message as every account that has it stores it now. */
export type MessageEdited = { ok: true; messages: Message[] }
/** PUT /api/groups/{key}/topic and …/note: what the companions read of the place now. */
export type ContextView = Pick<Timeline, 'topic_from' | 'topic_at' | 'window_from' | 'window_at' | 'note'> & { ok: true }

/** PATCH /api/bots/{id}: send only what changed (at least one field). Answers {ok: true}. */
export type BotPatch = {
  mode?: BotMode
  name?: string
  aliases?: string[]
  provider_id?: string | null
  backup_provider_id?: string | null
  task_provider_id?: string | null
  /** 每小时最多说几次: 1–300. */
  hourly_limit?: number
  /** 聊天预设; null: none. */
  chat_preset_id?: number | null
}

/** PATCH /api/bots/{id}/channels/{channel_id}. Answers {ok: true}. */
export type ChannelPatch = {
  enabled?: boolean
  activity?: Activity
  /** Integer seconds, 0–600. */
  cooldown_seconds?: number
  /** null = no persona. */
  persona_id?: number | null
  sticker_mode?: StickerMode
  voice_mode?: StickerMode
  /** 语音频率: percent of the replies the model did not mark that are spoken anyway. */
  voice_rate?: number
  reply_lines?: number
  split_rate?: number
  use_slang?: boolean
  answer_questions?: boolean
  answer_tone?: string
  chat_tone?: string
  recorder?: boolean
  welcome?: boolean
  welcome_voice?: boolean
  welcome_delay?: number
  welcome_note?: string
  birthday?: boolean
  remember?: boolean
  opener?: boolean
  opener_quiet?: number
  opener_daily?: number
}

// ---- 问题记录 (/api/issues) ----

export type IssueKind = 'unsolved' | 'wrong' | 'bug' | 'request' | 'feedback'
export type IssueStatus = 'open' | 'done' | 'ignored'

/** What a group's 记录官 wrote down: who said it, when, and what the bots answered. */
export type Issue = {
  id: number
  group_id: string
  group_name: string
  bot_id: string
  bot_name: string
  message_id: number | null
  said_at: number
  speaker: string
  speaker_id: string
  kind: IssueKind
  summary: string
  quote: string
  ai_reply: string
  status: IssueStatus
  created_at: number
  reported_at: number | null
}

export type IssuesView = {
  issues: Issue[]
  groups: { group_id: string; name: string }[]
  counts: Record<IssueStatus, number>
  recorders: { bot_id: string; bot_name: string; group_id: string; group_name: string }[]
  /** The daily digest: the QQ number it goes to ("" = off) and the times of day ("HH:MM"). */
  digest: { to: string; times: string[] }
}

export type IssuesRun = { ok: boolean; detail: string }

export type StickerStatus = 'pending' | 'ready' | 'unsuitable' | 'failed'

/** One collected 表情包. */
export type Sticker = {
  id: number
  sha256: string
  kind: 'image' | 'mface' | 'upload' | 'drawn'
  content_type: string
  bytes: number
  width: number
  height: number
  animated: boolean
  group_key: string
  seen_count: number
  first_seen_at: number
  last_seen_at: number
  status: StickerStatus
  status_at: number
  /** Why it is unsuitable or failed. */
  note: string
  description: string
  /** The words in the picture. */
  caption: string
  tags: string[]
  /** The description was changed by hand. */
  edited: boolean
  /** 「保留」: never removed to make room. */
  kept: boolean
  /** 收藏: when you starred it. */
  starred_at: number | null
  /** Only this bot sends it (a drawn sticker of its character); null: any bot. */
  bot_id: string | null
  used_count: number
  last_used_at: number | null
}

export const stickerUrl = (sticker: Pick<Sticker, 'id' | 'sha256'>) =>
  `/api/stickers/${sticker.id}/image?v=${sticker.sha256.slice(0, 12)}`

export type StickerSettings = {
  vision_provider: string | null
  max_count: number
  max_mb: number
  describe_per_hour: number
  /** 图片说明: pictures in the chat the vision model may look at per hour; 0 turns it off. */
  notes_per_hour: number
  hourly_per_bot: number
  group_gap: number
}

/** GET /api/stickers: a page of the collection, and everything the page's settings show. */
export type StickerList = {
  items: Sticker[]
  total: number
  settings: StickerSettings
  /** The chosen vision model loaded (false: none chosen, or it is gone / broken). */
  vision_loaded: boolean
  /** A loaded model can draw (a Codex one). */
  can_draw: boolean
  count: number
  bytes: number
  counts: Partial<Record<StickerStatus, number>>
  groups: { key: string; name: string; collect: boolean }[]
  /** How many stickers each bot has to itself ("": those any bot may send). */
  owners: Record<string, number>
}

export type SlangEntry = {
  id: number
  group_key: string
  term: string
  meaning: string
  example: string
  /** "auto": learned; "edited": changed or confirmed by hand; "manual": added by hand. */
  source: 'auto' | 'edited' | 'manual'
  hits: number
  first_seen_at: number
  last_seen_at: number
  updated_at: number
}

export type SlangRun = {
  id: number
  group_key: string
  started_at: number
  duration_ms: number
  messages: number
  added: number
  updated: number
  dropped: number
  detail: string
  error: string | null
}

/** GET /api/slang?group=: every group, and the chosen one's terms and recent learning runs. */
export type SlangView = {
  groups: { key: string; name: string; learn: boolean; learned_at: number | null; terms: number }[]
  group: string
  settings: { provider_id: string | null; default_provider: string | null; provider_loaded: boolean }
  entries: SlangEntry[]
  runs: SlangRun[]
}

// ---- 长期记忆 (/api/memories) ----

export type MemoryKind = 'like' | 'fact' | 'promise'

export type Memory = {
  id: number
  place: string
  person_id: string
  person: string
  /** 约定 only: the bot it was made with (only that bot is told); null for 喜好 and 情况. */
  bot_id: string | null
  bot_name: string
  kind: MemoryKind
  content: string
  /** 约定 only: YYYY-MM-DD. */
  due: string | null
  /** "manual": added or edited here; learning leaves it alone. */
  source: 'learned' | 'manual'
  created_at: number
  updated_at: number
  used_at: number | null
}

export type MemoryPlace = {
  /** "qq:group:123", or "chat:<channel id>" for one private chat. */
  key: string
  name: string
  kind: 'group' | 'private'
  /** The bots that have 长期记忆 on here. */
  bots: string[]
  count: number
  learned_at: number | null
  detail: string
  error: string
}

/** POST /api/memories/learn's answer. */
export type MemoryRun = { place: string; at: number; detail: string; error: string }

/** GET /api/memories?place=: every place, and what is remembered in the chosen one. */
export type MemoryView = {
  places: MemoryPlace[]
  place: string
  /** Our bots in the chosen place: who a 约定 may be with. */
  bots: { id: string; name: string }[]
  settings: { provider_id: string | null; provider_loaded: boolean }
  memories: Memory[]
}

/** GET /api/bots/{id}/groups: the QQ groups the bot's account is in. */
export type BotGroup = { channel_id: number; group_id: string; name: string; joined: boolean }
/** fresh = read from QQ just now; otherwise the list stored when the account last connected. */
export type BotGroups = { fresh: boolean; groups: BotGroup[] }

/** POST /api/bots/{id}/channels: take part in another group. Answers 201 {ok: true, channel_id}. */
export type ChannelCreate = { channel_id: number; activity: Activity; persona_id?: number }
export type PrivateCreate = { user_id: string; persona_id?: number }

// ---- Models (/api/providers) ----

export type ProviderKind = 'openai_chat' | 'openai_responses' | 'anthropic' | 'gemini' | 'codex'

/** Options the backend accepts, per kind (anything else is rejected). Omitted = default. */
export type ProviderOptions = {
  /** All kinds: "" or http(s)://host:port. */
  proxy?: string
  /** All kinds: 1–300 seconds (default 40). */
  timeout?: number
  /** openai_chat and gemini: 0–2; omitted = the model's default. */
  temperature?: number
  /** openai_chat, openai_responses, anthropic and gemini: a JSON object merged into the request body. */
  extra_body?: Record<string, unknown>
  /** openai_responses only (default "text"). */
  input_format?: 'text' | 'messages'
  /** anthropic only (default "x-api-key"): how the key is sent; some relays want a Bearer header. */
  auth_header?: 'x-api-key' | 'bearer'
  /** anthropic and gemini (default "low"), codex (default: OpenAI's own): how much the model thinks before
   * replying. */
  effort?: 'low' | 'medium' | 'high'
  /** anthropic only (default off): search the web when answering a question; billed per search. */
  web_search?: boolean
  /** openai_chat only (default off): let a desk companion use her tools (read pages, reminders, records)
   * on this model; not every gateway passes tools through. */
  tools?: boolean
  /** codex only (default ~/.codex/auth.json). */
  auth_file?: string
}

/** POST /api/providers/models: the model names the interface offers, or why it could not be asked. */
export type ProviderModels = { ok: true; models: string[] } | { ok: false; error: string }

export type ProviderUser = { bot_id: string; name: string; mode: BotMode }

/** GET /api/providers (sorted by id); POST and PATCH answer one of these. The key value is never sent. */
export type ProviderView = {
  id: string
  kind: ProviderKind
  base_url: string
  model: string
  /** Stored options as-is (may hold keys that no longer apply). */
  options: Record<string, unknown>
  /** Name of the .env entry holding the key; "" for codex. Never shown to the user. */
  key_ref: string
  key_set: boolean
  /** The key comes from a system environment variable, so editing it here would not take effect. */
  key_from_env: boolean
  /** Other models using the same key entry: changing the key changes it for them too. */
  key_shared_with: string[]
  used_by: ProviderUser[]
  /** null when the model is not loaded (see build_error). */
  health: ProviderHealth | null
  build_error: string | null
}

/** POST /api/providers → 201 ProviderView. 409 duplicate id or key name in use. */
export type ProviderCreate = {
  id: string
  kind: ProviderKind
  base_url: string
  model: string
  options?: ProviderOptions
  key?: string
}

/** PATCH /api/providers/{id} → 200 ProviderView. `options` replaces the stored options wholesale. */
export type ProviderPatch = {
  kind?: ProviderKind
  base_url?: string
  model?: string
  options?: ProviderOptions
  key?: string
  clear_key?: boolean
}

/** POST /api/providers/{id}/test (a model that failed to load answers ok: false with its error). */
export type ProviderTestResult = { ok: boolean; text?: string; latency_ms?: number; error?: string }

// ---- Personas (/api/personas) ----

export type PersonaUse = { bot_id: string; bot_name: string; channel_id: number; channel_name: string }

/** GET /api/personas (sorted by name); POST (201) and PATCH answer one of these. */
export type Persona = {
  id: number
  name: string
  content: string
  /** 说话示例, up to 1000 characters; "" when there are none. */
  examples: string
  updated_at: number
  used_by: PersonaUse[]
}

/** POST /api/personas. name 1–40, content 1–4000 code points; 409 duplicate name. */
export type PersonaCreate = { name: string; content: string }

/** PATCH /api/personas/{id}: at least one field; 409 when renamed onto an existing name. */
export type PersonaPatch = { name?: string; content?: string; examples?: string }

// ---- Usage (/api/usage?days=N) ----

export type UsageDays = 1 | 7 | 14

export type UsageProvider = {
  provider_id: string
  /** Seen in the call log but no longer configured. */
  deleted: boolean
  /** Attempts: a retry counts again. calls = ok + errors. */
  calls: number
  ok: number
  errors: number
  /** 0–1, null when calls = 0. */
  error_rate: number | null
  /** Successful calls only; null when there are none. */
  avg_latency_ms: number | null
  p95_latency_ms: number | null
  prompt_tokens: number
  completion_tokens: number
  /** Successful calls that reported token counts; 0 = this model does not report them. */
  token_calls: number
}

export type UsageBot = {
  bot_id: string
  name: string
  calls: number
  prompt_tokens: number
  completion_tokens: number
  outcomes: Record<Outcome, number>
}

export type UsageDay = {
  /** Local date, YYYY-MM-DD. */
  day: string
  provider_id: string
  calls: number
  errors: number
  prompt_tokens: number
  completion_tokens: number
}

export type UsageError = {
  at: number
  provider_id: string
  /** null for 测试一下 calls. */
  bot_id: string | null
  bot_name: string | null
  error: string
}

export type UsagePurpose = {
  bot_id: string
  purpose: string
  label: string
  calls: number
  prompt_tokens: number
  completion_tokens: number
}

export type Usage = {
  /** Unix seconds: local midnight (days − 1) days ago. */
  since: number
  days: UsageDays
  providers: UsageProvider[]
  bots: UsageBot[]
  /** Bot id -> its background tasks started in range; their tokens are part of the bot's. Absent on an
   * older nest. */
  tasks?: Record<string, { tasks: number; tokens: number; steps: number }>
  /** What the calls were for, per bot ('': no bot). Absent on an older nest. */
  purposes?: UsagePurpose[]
  /** Every day in range for every model with calls in range, zero-filled. */
  daily: UsageDay[]
  /** Newest first, at most 20. */
  recent_errors: UsageError[]
}

// ---- 监控 (/api/watches) ----

/** feed = 订阅 (RSS/Atom), page = 网页变化, price = 价格. */
export type WatchKind = 'feed' | 'page' | 'price' | 'discord'
/** preview = 试运行 (the message is only recorded), push = 推送 (really sent). */
export type WatchMode = 'preview' | 'push'
export type WatchTargetKind = 'group' | 'private' | 'desk'
/** baseline: the first check after adding (or after changing what is watched) only remembers what is there. */
export type WatchOutcome = 'baseline' | 'unchanged' | 'changed' | 'error'
/**
 * What became of the run's message: sent, recorded only (试运行), held back (the bot is paused), or the send
 * failed / its result is unknown. null: no message, or one not sent for another reason (see `detail`).
 */
export type WatchDelivered = 'sent' | 'preview' | 'paused' | 'failed' | 'unknown'

/** One check (GET /api/watches/{id}/runs, POST /api/watches/{id}/run, SSE "watch"). */
export type WatchRun = {
  id: number
  started_at: number
  duration_ms: number
  outcome: WatchOutcome
  /** New entries (订阅) or 1 for a change. */
  changes: number
  /** What happened, in Chinese. */
  detail: string
  /** The text pushed, or that would have been. */
  message: string | null
  delivered: WatchDelivered | null
  error: string | null
}

/** GET /api/watches (sorted by name); POST (201) and PATCH answer one of these. */
export type WatchView = {
  id: number
  name: string
  kind: WatchKind
  url: string
  /** CSS selector; "" = the whole page (always "" for 订阅). */
  selector: string
  /** 价格 only: push only when the new price is at or below it. */
  threshold: number | null
  interval_minutes: number
  bot_id: string
  bot_name: string
  target_kind: WatchTargetKind
  /** QQ group number, or the QQ number for 私聊. */
  target_id: string
  /** The group's name, or 「私聊 <id>」. */
  target_name: string
  /** The model that rewrites the message; null = the plain list. */
  provider_id: string | null
  instructions: string
  /** What its bot does in the background with what was found ('': nothing). */
  task_goal: string
  use_proxy: boolean
  mode: WatchMode
  enabled: boolean
  last_run_at: number | null
  next_run_at: number | null
  /** A check is in progress right now (scheduled or 立即检查). */
  running: boolean
  last_run: WatchRun | null
  /** The newest run that has a message (sent or would have been), even if later checks were quiet. */
  last_message: WatchRun | null
  counts: { runs_7d: number; changes_7d: number; errors_7d: number }
}

/**
 * POST /api/watches → 201 WatchView. name 1–40; url http(s) ≤ 1000; selector ≤ 300, required for 价格;
 * threshold 价格 only, > 0; interval 5–1440; for a group target the bot's account must be in it; a 私聊 target is
 * 5–12 digits; instructions ≤ 500.
 */
export type WatchCreate = {
  name: string
  kind: WatchKind
  url: string
  selector?: string
  threshold?: number | null
  interval_minutes: number
  bot_id: string
  target_kind: WatchTargetKind
  target_id: string
  provider_id?: string | null
  instructions?: string
  task_goal?: string
  use_proxy?: boolean
  mode?: WatchMode
  enabled?: boolean
}

/** PATCH /api/watches/{id} → WatchView: only what changed. Changing kind, url or selector starts over (baseline). */
export type WatchPatch = Partial<WatchCreate>

/** GET /api/watches/targets: for each bot, the groups its account is in. */
export type WatchTarget = {
  bot_id: string
  bot_name: string
  groups: { group_id: string; name: string }[]
  /** It can message people on its platform, and there is a chat with it in the app. Absent on an older nest. */
  platform?: boolean
  desk?: boolean
}

/** SSE "watch": a check finished. */
export type WatchEvent = { watch_id: number; run: WatchRun }

/** GET /api/auth (no sign-in needed): what the sign-in screen can offer this browser. */
export type AuthInfo = {
  signed_in: boolean
  password_set: boolean
  local: boolean
  /** How this machine opens the console without a password, e.g. "双击 启动.bat". */
  start_hint?: string
}

/** A browser that signed in with the password. */
export type RemoteDevice = {
  id: string
  ip: string
  agent: string
  created_at: number
  last_seen_at: number
  /** The browser asking. */
  current: boolean
}

/** GET /api/remote: opening the console from other devices. */
export type RemoteView = {
  /** Other devices can connect now. */
  enabled: boolean
  /** What the next start will do (.env NEST_REMOTE); differs from `enabled` until nest restarts. */
  configured: boolean
  port: number
  /** This machine's local-network and Tailscale addresses, as links. */
  addresses: { url: string; kind: 'lan' | 'tailscale' }[]
  /** Its names (Bonjour .local, Tailscale, NEST_ALLOWED_HOSTS), as links. */
  names: { url: string; name: string }[]
  password_set: boolean
  devices: RemoteDevice[]
}

// ---- 项目资料 (/api/knowledge) ----

export type KnowledgeBaseView = {
  id: number
  name: string
  folder: string
  sections: number
  files: Record<string, number>
  loaded_at: number | null
  vectors: boolean
  problem: string
  forward_to: string
  /** The project's source checkout read when the docs do not answer (看源码), "" for none. Absent on an
   * older nest. */
  source_dir?: string
  /** That checkout now: null when none is set. */
  source?: { ready: boolean; commit: string; date: string; files: number } | null
  groups: string[]
}

export type KnowledgeView = {
  bases: KnowledgeBaseView[]
  groups: { group_key: string; name: string; base_id: number | null }[]
  models: { embed: string; rerank: string; embed_up: boolean; rerank_up: boolean }
}

export type AskStep = { id: string; title: string; score: number }

export type AskResult = {
  found: boolean
  best: number
  reranked: boolean
  degraded: string
  took_ms: number
  sections: { id: string; title: string; file: string; score: number; text: string }[]
  steps: Record<string, AskStep[]>
}

export type KnowledgeGap = {
  id: number
  base_id: number
  group_key: string
  group_name: string
  asker: string
  question: string
  answer: string
  reason: 'not_found' | 'uncertain'
  status: 'open' | 'answered' | 'ignored'
  created_at: number
  forwarded_at: number | null
  note_id: number | null
  /** 看源码: what the bot worked out from the source ("" when it did not read it), whether it was sure
   * (then it posted it in the group), and the files it rests on ("\n"-joined). Absent on an older nest. */
  analysis?: string
  analysis_sure?: number
  analysis_files?: string
}

export type KnowledgeNote = { id: number; title: string; body: string; created_at: number }

export type GapsView = { gaps: KnowledgeGap[]; notes: KnowledgeNote[] }
