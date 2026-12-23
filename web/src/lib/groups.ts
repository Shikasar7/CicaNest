/** 桌面群: you and several companions in one chat, in the desk only. */

export type GroupMember = { bot_id: string; name: string; channel_id: number; activity: string }
export type DeskGroup = {
  id: number
  name: string
  created_by: string
  members: GroupMember[]
  view: number | null
  /** 长期记忆 / 学黑话 of what is said there. Absent on an older nest. */
  remember?: boolean
  slang?: boolean
  /** 免打扰: messages still come, without a badge count or the tray blinking. Absent on an older nest. */
  muted?: boolean
  last: { text: string; from_self: boolean; sender_name: string; sent_at: number; sticker: boolean } | null
}
export type Companion = { bot_id: string; name: string }

/** What the list shows under the group's name. */
export function groupLine(group: DeskGroup): string {
  const last = group.last
  if (!last) return group.members.map((m) => m.name).join('、')
  const said = last.sticker ? '[表情]' : last.text.replace(/\s+/g, ' ').trim() || '[消息]'
  return `${last.sender_name}：${said}`
}

type Speaker = { sender_id: string; from_self: boolean }

/** Desk groups have a single human. Unknown/retired companions aren't the user. */
export function isGroupUser(message: Speaker): boolean {
  return !message.from_self && message.sender_id === 'desk'
}

/** New copies carry a full bot ID. For older rows never pick a same-number member at random. */
export function groupSpeaker(group: DeskGroup, message: Speaker): GroupMember | undefined {
  if (isGroupUser(message)) return undefined
  if (message.from_self) return group.members.find((m) => m.channel_id === group.view)
  if (message.sender_id.includes(':')) return group.members.find((m) => m.bot_id === message.sender_id)
  const matches = group.members.filter((m) => m.bot_id.slice(m.bot_id.indexOf(':') + 1) === message.sender_id)
  return matches.length === 1 ? matches[0] : undefined
}
