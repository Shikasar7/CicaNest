'use strict'

const assert = require('node:assert/strict')
const test = require('node:test')

const withoutElectron = require('./without-electron')
const { editMenu } = withoutElectron(() => require('../src/edit-menu'))

const labels = (items) => items.map((item) => (item.type === 'separator' ? '—' : item.label))

test('an input gets 剪切、复制、粘贴 and 全选, each only when it can', () => {
  const items = editMenu({ isEditable: true, editFlags: { canCopy: false, canCut: false, canPaste: true, canUndo: true } })
  assert.deepEqual(labels(items), ['撤销', '—', '剪切', '复制', '粘贴', '—', '全选'])
  const enabled = Object.fromEntries(items.filter((i) => i.label).map((i) => [i.label, i.enabled]))
  assert.deepEqual(enabled, { 撤销: true, 剪切: false, 复制: false, 粘贴: true, 全选: true })
})

test('selected words on the page can be copied', () => {
  assert.deepEqual(labels(editMenu({ selectionText: '晚安' })), ['复制'])
  assert.equal(editMenu({ selectionText: '晚安' })[0].role, 'copy')
})

test('a link can be copied, and nothing at all opens no menu', () => {
  assert.deepEqual(editMenu({ linkURL: 'https://example.com/a' }), [{ label: '复制链接', copyLink: 'https://example.com/a' }])
  assert.deepEqual(labels(editMenu({ selectionText: '看这个', linkURL: 'https://example.com/a' })), ['复制', '—', '复制链接'])
  assert.deepEqual(editMenu({ linkURL: 'javascript:alert(1)' }), [])
  assert.deepEqual(editMenu({ selectionText: '   ' }), [])
  assert.deepEqual(editMenu({}), [])
})
