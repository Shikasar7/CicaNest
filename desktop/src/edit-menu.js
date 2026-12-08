'use strict'

// The right-click menu a browser would have (剪切、复制、粘贴、全选), which Electron leaves out: on the words of an
// input, on words you selected, on a link. A page that makes its own menu (a message in the chat window) calls
// preventDefault and Electron then never asks for this one.

const { BrowserWindow, Menu } = require('electron')

const SAFE_LINK = /^(https?|mailto):/i

/** The menu for what was right-clicked (Electron's context-menu params), as a Menu template; [] for nothing. */
function editMenu({ isEditable = false, selectionText = '', linkURL = '', editFlags = {} } = {}) {
  const items = []
  if (isEditable) {
    items.push(
      { role: 'undo', label: '撤销', enabled: Boolean(editFlags.canUndo) },
      { type: 'separator' },
      { role: 'cut', label: '剪切', enabled: Boolean(editFlags.canCut) },
      { role: 'copy', label: '复制', enabled: Boolean(editFlags.canCopy) },
      { role: 'paste', label: '粘贴', enabled: Boolean(editFlags.canPaste) },
      { type: 'separator' },
      { role: 'selectAll', label: '全选', enabled: editFlags.canSelectAll !== false },
    )
  } else if (selectionText.trim()) {
    items.push({ role: 'copy', label: '复制' })
  }
  if (linkURL && SAFE_LINK.test(linkURL)) {
    if (items.length) items.push({ type: 'separator' })
    items.push({ label: '复制链接', copyLink: linkURL })
  }
  return items
}

/** Gives every page in `contents` that menu (app.on('web-contents-created')). */
function attachEditMenu(contents, clipboard) {
  contents.on('context-menu', (_event, params) => {
    const template = editMenu(params).map(({ copyLink, ...item }) =>
      copyLink ? { ...item, click: () => clipboard.writeText(copyLink) } : item,
    )
    if (!template.length) return
    const window = BrowserWindow.fromWebContents(contents) ?? undefined
    Menu.buildFromTemplate(template).popup({ window })
  })
}

module.exports = { editMenu, attachEditMenu }
