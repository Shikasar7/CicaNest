'use strict'

const test = require('node:test')
const assert = require('node:assert/strict')

const withoutElectron = require('./without-electron')
const { summarize } = withoutElectron(() => require('../src/tray'))

test('accounts not online are said in words, without the amber dot', () => {
  const account = (state) => ({ status: { state } })
  assert.deepEqual(summarize([]), { kind: 'ok', summary: '还没有添加账号' })
  assert.deepEqual(summarize([account('connected'), account('connected')]), { kind: 'ok', summary: '2 个号在线' })
  assert.deepEqual(summarize([account('connected'), account('offline')]), { kind: 'ok', summary: '1 个号在线，1 个没上线' })
  assert.deepEqual(summarize([account('offline')]), { kind: 'ok', summary: '号没上线' })
})
