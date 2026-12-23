'use strict'

const assert = require('node:assert/strict')
const http = require('node:http')
const { test } = require('node:test')

const withoutElectron = require('./without-electron')
const { EventStream } = withoutElectron(() => require('../src/events'))

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

/** A nest whose first live connection says hello and then nothing ever again (as a connection that died
 * without a word looks from this end); later ones say hello and a message. */
async function quietNest() {
  const opened = []
  const server = http.createServer((req, res) => {
    opened.push(req.headers.authorization)
    res.writeHead(200, { 'content-type': 'text/event-stream' })
    res.write('event: hello\ndata: {"accounts":[]}\n\n')
    if (opened.length > 1) res.write('event: message\ndata: {"channel_id":1,"text":"在吗"}\n\n')
  })
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
  return { server, opened, port: server.address().port }
}

test('a live connection that falls silent is given up and opened again', async () => {
  const { server, opened, port } = await quietNest()
  const heard = []
  const stream = new EventStream({
    config: { remote: false, port },
    nest: { readRuntime: () => ({ token: 'Bearer-less token' }) },
    onEvent: (kind, data) => heard.push([kind, data.text ?? '']),
  })
  stream.silentMs = 150
  stream.start()
  try {
    for (let i = 0; i < 60 && !heard.some(([kind]) => kind === 'message'); i++) await sleep(50)
    assert.ok(opened.length >= 2, `connected ${opened.length} time(s)`)
    assert.deepEqual(
      heard.filter(([kind]) => kind === 'message'),
      [['message', '在吗']],
    )
    assert.equal(opened[0], 'Bearer Bearer-less token')
  } finally {
    stream.stop()
    server.closeAllConnections()
    server.close()
  }
})

test('one that keeps talking is left alone', async () => {
  const opened = []
  const server = http.createServer((req, res) => {
    opened.push(1)
    res.writeHead(200, { 'content-type': 'text/event-stream' })
    res.write('event: hello\ndata: {}\n\n')
    const ping = setInterval(() => res.write('event: ping\ndata: {}\n\n'), 40)
    req.on('close', () => clearInterval(ping))
  })
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
  const stream = new EventStream({
    config: { remote: false, port: server.address().port },
    nest: { readRuntime: () => ({ token: 't' }) },
    onEvent: () => {},
  })
  stream.silentMs = 150
  stream.start()
  try {
    await sleep(600)
    assert.equal(opened.length, 1)
  } finally {
    stream.stop()
    server.closeAllConnections()
    server.close()
  }
})
