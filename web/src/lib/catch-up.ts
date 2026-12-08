import type { Message } from './api.ts'

/** A chat's messages after reading its newest `fresh` again (on reconnecting): what was read further back
 * stays, everything from the first fresh one on is as nest has it now. */
export function caughtUp(current: Message[] | null, fresh: Message[]): Message[] | null {
  if (!fresh.length) return current
  return [...(current ?? []).filter((m) => m.id < fresh[0].id), ...fresh]
}
