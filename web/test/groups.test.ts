import assert from 'node:assert/strict'
import { test } from 'node:test'

import { groupSpeaker, isGroupUser, type DeskGroup } from '../src/lib/groups.ts'

const group: DeskGroup = {
  id: 1, name: 'mixed', view: 2, created_by: 'user', last: null,
  members: ['qq:42', 'telegram:42', 'qq:99'].map((bot_id, i) => ({
    bot_id, channel_id: i + 1, name: bot_id, activity: 'active',
  })),
}
const said = (sender_id: string, from_self = false) => ({ sender_id, from_self })

test('a desk group keeps same-number members separate, even if the viewer is not first', () => {
  assert.equal(groupSpeaker(group, said('qq:42'))?.bot_id, 'qq:42')
  assert.equal(groupSpeaker(group, said('telegram:42'))?.bot_id, 'telegram:42')
  assert.equal(groupSpeaker(group, said('42', true))?.bot_id, 'telegram:42')
})

test('legacy and former members are not the user, even if their avatar cannot be resolved', () => {
  assert.equal(groupSpeaker(group, said('99'))?.bot_id, 'qq:99')
  assert.equal(groupSpeaker(group, said('42')), undefined)
  assert.equal(isGroupUser(said('42')), false)
  assert.equal(isGroupUser(said('qq:7')), false)
  assert.equal(isGroupUser(said('desk')), true)
})
