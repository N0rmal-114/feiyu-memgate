// The client against a real HTTP server made with node:http: no mocked fetch.
import test from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import net from 'node:net'
import { createClient, MOODS, validContext } from '../src/client.js'
import { cleanCues } from '../src/shared.js'

const TOKEN = 'tok-test-fake-0123456789'

// A server that records every request and answers with `respond(req, res, body)`.
async function startServer(respond) {
  const requests = []
  const server = http.createServer((req, res) => {
    const chunks = []
    req.on('data', (c) => chunks.push(c))
    req.on('end', () => {
      const raw = Buffer.concat(chunks)
      let json = null
      try {
        json = JSON.parse(raw.toString('utf8'))
      } catch {}
      const entry = { method: req.method, url: req.url, headers: req.headers, raw, json }
      requests.push(entry)
      respond(req, res, entry)
    })
  })
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
  const url = `http://127.0.0.1:${server.address().port}`
  const close = async () => {
    server.closeAllConnections()
    await new Promise((resolve) => server.close(resolve))
  }
  return { url, requests, close }
}

const json = (res, status, body) => {
  const raw = Buffer.from(typeof body === 'string' ? body : JSON.stringify(body))
  res.writeHead(status, { 'content-type': 'application/json', 'content-length': raw.length })
  res.end(raw)
}

const usual = (req, res) => {
  if (req.url === '/v1/recall') return json(res, 200, { results: [{ id: 'a', source: 'core', text: 'likes tea', score: 0.9 }], more: 2 })
  if (req.url.startsWith('/healthz')) return json(res, 200, { status: 'ok' })
  return json(res, 200, { status: 'ok' })
}

function logs() {
  const lines = []
  return { lines, logger: { warn: (m) => lines.push(String(m)) } }
}

// Runs fn(client, server, log) against a fresh server and always cleans up.
async function withServer(respond, fn, options = {}) {
  const server = await startServer(respond)
  const log = logs()
  try {
    await fn(createClient({ url: server.url, token: TOKEN, logger: log.logger, ...options }), server, log)
  } finally {
    await server.close()
  }
}

test('recall: route, headers and body as the gateway expects', () =>
  withServer(usual, async (client, server) => {
    const detail = await client.recallDetail('我喜欢喝什么茶？')
    assert.deepEqual(detail, { results: [{ id: 'a', source: 'core', text: 'likes tea', score: 0.9 }], more: 2, failed: 0, busy: 0 })
    const [req] = server.requests
    assert.equal(req.method, 'POST')
    assert.equal(req.url, '/v1/recall')
    assert.equal(req.headers.authorization, `Bearer ${TOKEN}`)
    assert.equal(req.headers['content-type'], 'application/json')
    assert.equal(req.headers['content-length'], String(req.raw.length))
    assert.deepEqual(req.json, { query: '我喜欢喝什么茶？', limit: 8 })
    // UTF-8 as it is, not \uXXXX escapes.
    assert.ok(req.raw.includes(Buffer.from('我喜欢喝什么茶')))
    assert.ok(!req.raw.toString('latin1').includes('\\u'))
  }))

test('recall limit option', () =>
  withServer(usual, async (client, server) => {
    await client.recallDetail('hello')
    assert.equal(server.requests[0].json.limit, 3)
  }, { recallLimit: 3 }))

test('remember: saved, skipped, unsure; body shape', () =>
  withServer((req, res) => json(res, 200, { status: server_status }), async (client, server) => {
    for (const [status, expected] of [['ok', 'saved'], ['skipped', 'skipped'], ['who knows', 'unsure'], [5, 'unsure']]) {
      server_status = status
      assert.equal(await client.rememberStatus('my name is Fish'), expected)
    }
    assert.equal(server.requests[0].url, '/v1/remember')
    assert.deepEqual(server.requests[0].json, { messages: [{ role: 'user', content: 'my name is Fish' }] })
    server_status = 'ok'
    const messages = [{ role: 'user', content: 'I moved', time: '2026-11-14T12:00:00+08:00', speaker: 'guest', extra: 'dropped' }, { role: 'assistant', content: 'Nice' }]
    assert.equal(await client.rememberMessages(messages), 'saved')
    assert.deepEqual(server.requests.at(-1).json.messages, [
      { role: 'user', content: 'I moved', time: '2026-11-14T12:00:00+08:00', speaker: 'guest' },
      { role: 'assistant', content: 'Nice' },
    ])
  }))
let server_status = 'ok'

test('remember: rememberStatus takes the time of the message and sends it as the message time', () =>
  withServer((req, res) => json(res, 200, { status: 'ok' }), async (client, server) => {
    const time = '2026-11-17T20:15:03+09:00'
    assert.equal(await client.rememberStatus('The class moved to Thursdays', { time }), 'saved')
    assert.deepEqual(server.requests[0].json, { messages: [{ role: 'user', content: 'The class moved to Thursdays', time }] })
    // Without a time, or with one that is not text, the body is what it always was.
    await client.rememberStatus('a', { time: undefined })
    await client.rememberStatus('b', { time: 5 })
    await client.rememberStatus('c')
    assert.deepEqual(server.requests.slice(1).map((r) => r.json), [
      { messages: [{ role: 'user', content: 'a' }] },
      { messages: [{ role: 'user', content: 'b' }] },
      { messages: [{ role: 'user', content: 'c' }] },
    ])
    // A time over the gateway's limit of 40 characters is not sent at all.
    assert.equal(await client.rememberStatus('d', { time: 'x'.repeat(41) }), 'failed')
    assert.equal(server.requests.length, 4)
  }))

test('used: sends source and id only', () =>
  withServer(usual, async (client, server) => {
    assert.equal(await client.reportUsed([{ id: 'a', source: 'private', text: 'never sent', score: 1 }, { id: 'b', source: 'private' }]), true)
    assert.equal(server.requests[0].url, '/v1/used')
    assert.deepEqual(server.requests[0].json, { used: [{ source: 'private', id: 'a' }, { source: 'private', id: 'b' }] })
  }))

test('every error code maps to the Python outcome', () => {
  const table = [
    // [status, code, remember, used]
    [429, 'daily_limit', 'limited'],
    [500, 'guard_error', 'failed'], [403, 'forbidden', 'failed'], [403, 'unknown_tenant', 'failed'],
    [403, 'tenant_mismatch', 'failed'], [413, 'too_large', 'failed'], [401, 'unauthorized', 'failed'],
    [429, 'rate_limited', 'failed'], [503, 'busy', 'failed'], [411, 'length_required', 'failed'],
    [404, 'not_found', 'failed'], [405, 'method_not_allowed', 'failed'], [400, 'bad_messages', 'failed'],
    [500, 'bad_anything', 'failed'], [502, 'backend_unavailable', 'unsure'], [500, 'internal', 'unsure'],
    [500, 'something_new', 'unsure'], [500, null, 'unsure'], [409, 'something_new', 'failed'], [409, null, 'failed'],
    [429, 'DAILY_LIMIT', 'failed'], [429, ['daily_limit'], 'failed'], [302, null, 'unsure'], [204, null, 'unsure'],
  ]
  return withServer((req, res) => {
    const [status, code] = current
    json(res, status, code === null ? { error: 'x' } : { error: 'x', code })
  }, async (client) => {
    for (const [status, code, expected] of table) {
      current = [status, code]
      assert.equal(await client.rememberStatus('x'), expected, `${status} ${JSON.stringify(code)}`)
      assert.equal(await client.recallDetail('x'), null)
      assert.equal(await client.reportUsed([{ source: 's', id: '1' }]), false)
    }
  })
})
let current = []

test('the text of an error never decides, only its code', () =>
  withServer((req, res) => json(res, 429, { error: 'daily limit' }), async (client) => {
    assert.equal(await client.rememberStatus('x'), 'failed')
  }))

test('error bodies that are not JSON objects still map by status', () => {
  const bodies = ['not json', '', '[1,2]', '"daily_limit"', 'null']
  return withServer((req, res) => json(res, status429 ? 429 : 500, bodies[i]), async (client) => {
    for (i = 0; i < bodies.length; i++) {
      status429 = true
      assert.equal(await client.rememberStatus('x'), 'failed')
      status429 = false
      assert.equal(await client.rememberStatus('x'), 'unsure')
    }
  })
})
let i = 0
let status429 = true

test('an error body over 4096 bytes is not read: the status decides', () =>
  withServer((req, res) => json(res, 429, `{"code": "daily_limit", "pad": "${'x'.repeat(5000)}"}`), async (client) => {
    assert.equal(await client.rememberStatus('x'), 'failed')
  }))

test('a reply body over 256 KiB is refused; exactly 256 KiB is read', () => {
  let n = 0
  return withServer((req, res) => json(res, 200, `{"status": "ok", "pad": "${'x'.repeat(n)}"}`), async (client) => {
    const base = '{"status": "ok", "pad": ""}'.length
    n = 256 * 1024 - base
    assert.equal(await client.rememberStatus('x'), 'saved')
    n += 1
    assert.equal(await client.rememberStatus('x'), 'unsure')
    n = 300000
    assert.equal(await client.recallDetail('x'), null)
  })
})

test('recall: null means could not look, [] means found nothing', () => {
  let body
  return withServer((req, res) => json(res, 200, body), async (client) => {
    body = { results: [] }
    assert.deepEqual(await client.recallDetail('x'), { results: [], more: 0, failed: 0, busy: 0 })
    for (body of [{}, { results: null }, { results: 'oops' }, { results: { text: 'x' } }, [], 'null', 'not json']) {
      assert.equal(await client.recallDetail('x'), null, JSON.stringify(body))
    }
    body = { results: [{ source: 'core', text: 'ok', score: 1 }, 5, { text: 3 }, null, 'x', [], { text: 'b' }], more: 3, failed: 1, busy: 2 }
    assert.deepEqual(await client.recallDetail('x'), { results: [{ source: 'core', text: 'ok', score: 1 }, { text: 'b' }], more: 3, failed: 1, busy: 2 })
    body = { results: [], more: true, failed: -2, busy: '1' }
    assert.deepEqual(await client.recallDetail('x'), { results: [], more: 0, failed: 0, busy: 0 })
  })
})

test('a slow server and the deadline', () =>
  withServer((req, res) => setTimeout(() => json(res, 200, { results: [], status: 'ok' }), 1500), async (client, server, log) => {
    const t0 = Date.now()
    assert.equal(await client.recallDetail('hello', { timeoutMs: 200 }), null)
    assert.equal(await client.rememberStatus('hello', { timeoutMs: 200 }), 'unsure')
    assert.equal(await client.reportUsed([{ source: 's', id: '1' }], { timeoutMs: 200 }), false)
    assert.ok(Date.now() - t0 < 1200, 'three calls end near their deadlines')
    assert.ok(log.lines.some((l) => l.includes('timeout')))
  }))

test('one absolute deadline: a server that drips the body cannot stretch it', () =>
  withServer((req, res) => {
    res.writeHead(200, { 'content-length': '1000' })
    const timer = setInterval(() => res.write(' '), 50)
    res.on('close', () => clearInterval(timer))
  }, async (client) => {
    const t0 = Date.now()
    assert.equal(await client.rememberStatus('hello', { timeoutMs: 400 }), 'unsure')
    assert.ok(Date.now() - t0 < 1500)
  }))

test('a caller signal ends the call; an aborted signal sends nothing', () =>
  withServer((req, res) => setTimeout(() => json(res, 200, { status: 'ok' }), 1500), async (client, server) => {
    const early = new AbortController()
    early.abort()
    assert.equal(await client.rememberStatus('x', { signal: early.signal }), 'failed')
    assert.equal(server.requests.length, 0)
    const later = new AbortController()
    setTimeout(() => later.abort(), 100)
    const t0 = Date.now()
    assert.equal(await client.rememberStatus('x', { signal: later.signal }), 'unsure')
    assert.ok(Date.now() - t0 < 1000)
  }))

test('a deadline already past sends nothing', () =>
  withServer(usual, async (client, server) => {
    assert.equal(await client.rememberStatus('x', { timeoutMs: 0 }), 'failed')
    assert.equal(await client.recallDetail('x', { timeoutMs: -5 }), null)
    assert.equal(server.requests.length, 0)
  }))

test('a server that closes the socket mid-response', () => {
  let mode = 'mid'
  return withServer((req, res) => {
    if (mode === 'early') return req.socket.destroy()
    res.writeHead(200, { 'content-length': '1000' })
    res.write('{"status": ')
    setTimeout(() => req.socket.destroy(), 20)
  }, async (client, server, log) => {
    assert.equal(await client.rememberStatus('x'), 'unsure')
    assert.equal(await client.recallDetail('x'), null)
    assert.equal(await client.reportUsed([{ source: 's', id: '1' }]), false)
    mode = 'early'
    assert.equal(await client.rememberStatus('x'), 'unsure')
    assert.equal(await client.recallDetail('x'), null)
    assert.ok(log.lines.length >= 5)
  })
})

test('connection refused is a definite failure', async () => {
  const probe = net.createServer()
  await new Promise((r) => probe.listen(0, '127.0.0.1', r))
  const port = probe.address().port
  await new Promise((r) => probe.close(r))
  const log = logs()
  const client = createClient({ url: `http://127.0.0.1:${port}`, token: TOKEN, logger: log.logger })
  assert.equal(await client.rememberStatus('x'), 'failed')
  assert.equal(await client.recallDetail('x'), null)
  assert.equal(await client.reportUsed([{ source: 's', id: '1' }]), false)
  assert.equal(await client.health(), null)
  assert.ok(log.lines.length >= 4)
})

test('redirects are refused and never followed', async () => {
  const target = await startServer(usual)
  try {
    await withServer((req, res) => {
      res.writeHead(302, { location: `${target.url}/steal`, 'content-length': '0' })
      res.end()
    }, async (client, server) => {
      assert.equal(await client.recallDetail('x'), null)
      assert.equal(await client.rememberStatus('x'), 'unsure')
      assert.equal(await client.reportUsed([{ source: 's', id: '1' }]), false)
      assert.equal(await client.health(), null)
      assert.equal(server.requests.length, 4)
      assert.equal(target.requests.length, 0)
    })
  } finally {
    await target.close()
  }
})

test('over-limit input is never sent and never cut', () =>
  withServer(usual, async (client, server) => {
    const user = (content) => ({ role: 'user', content })
    assert.equal(await client.recallDetail('x'.repeat(501)), null)
    assert.equal(await client.recallDetail('𝒳'.repeat(501)), null)
    for (const bad of ['', '  ', null, 5]) assert.equal(await client.recallDetail(bad), null)
    assert.equal(await client.rememberStatus('y'.repeat(4001)), 'failed')
    assert.equal(await client.rememberMessages([user('z'.repeat(4000)), user('z'.repeat(4000)), user('z'.repeat(4000)), user('z'.repeat(4000)), user('z')]), 'failed')
    assert.equal(await client.rememberMessages(Array(21).fill(user('x'))), 'failed')
    assert.equal(await client.rememberMessages([]), 'failed')
    assert.equal(await client.rememberMessages([{ role: 'system', content: 'x' }]), 'failed')
    assert.equal(await client.rememberMessages([user(' ')]), 'failed')
    assert.equal(await client.rememberMessages([{ ...user('x'), time: 't'.repeat(41) }]), 'failed')
    assert.equal(await client.rememberMessages([{ ...user('x'), speaker: 's'.repeat(65) }]), 'failed')
    assert.equal(await client.rememberStatus('  '), 'failed')
    assert.equal(await client.reportUsed([]), false)
    assert.equal(await client.reportUsed(Array(21).fill({ source: 's', id: '1' })), false)
    assert.equal(await client.reportUsed([{ source: 's' }]), false)
    assert.equal(server.requests.length, 0, 'the server saw no request')
    // At the limits, the text goes out whole.
    assert.deepEqual((await client.recallDetail('x'.repeat(500))).results.length, 1)
    assert.equal(await client.rememberStatus('记'.repeat(4000)), 'saved')
    assert.equal(server.requests[1].json.messages[0].content, '记'.repeat(4000))
  }))

test('configured: off unless http(s) with a token', async () => {
  const server = await startServer(usual)
  try {
    const off = [
      createClient({ url: '', token: TOKEN }), createClient({ url: server.url, token: '' }), createClient({ url: server.url, token: '  ' }),
      createClient({}), createClient({ url: 'file:///etc/passwd', token: TOKEN }), createClient({ url: 'ftp://x', token: TOKEN }),
      createClient({ url: 'not a url', token: TOKEN }), createClient({ url: server.url, token: 5 }),
    ]
    for (const client of off) {
      assert.equal(client.configured, false)
      assert.equal(await client.recallDetail('hello'), null)
      assert.equal(await client.rememberStatus('hello'), 'failed')
      assert.equal(await client.reportUsed([{ source: 's', id: '1' }]), false)
    }
    assert.equal(server.requests.length, 0)
    assert.equal(createClient({ url: server.url, token: TOKEN }).configured, true)
    assert.equal(createClient({ url: ` ${server.url}/// `, token: ` ${TOKEN} ` }).configured, true)
  } finally {
    await server.close()
  }
})

test('base URL: trailing slashes are dropped and a path prefix is kept', async () => {
  const server = await startServer(usual)
  try {
    const client = createClient({ url: `${server.url}/gw//?x=1#y`, token: TOKEN })
    await client.recallDetail('x')
    assert.equal(server.requests[0].url, '/gw/v1/recall')
    await createClient({ url: `${server.url}/`, token: TOKEN }).recallDetail('x')
    assert.equal(server.requests[1].url, '/v1/recall')
  } finally {
    await server.close()
  }
})

test('health: no token, deep flag, null on failure', () => {
  let ok = true
  return withServer((req, res) => (ok ? json(res, 200, req.url.endsWith('deep=1') ? { status: 'ok', stores: { private: 'ok' } } : { status: 'ok' }) : json(res, 503, { error: 'x' })), async (client, server) => {
    assert.deepEqual(await client.health(), { status: 'ok' })
    assert.deepEqual(await client.health({ deep: true }), { status: 'ok', stores: { private: 'ok' } })
    assert.deepEqual(server.requests.map((r) => [r.method, r.url]), [['GET', '/healthz'], ['GET', '/healthz?deep=1']])
    assert.equal(server.requests[0].headers.authorization, undefined)
    ok = false
    assert.equal(await client.health(), null)
  })
})

test('a token HTTP cannot carry fails before anything is sent', () =>
  withServer(usual, async (client, server) => {
    const odd = createClient({ url: server.url, token: 'tok-中文' })
    assert.equal(await odd.rememberStatus('x'), 'failed')
    assert.equal(await odd.recallDetail('x'), null)
    assert.equal(server.requests.length, 0)
  }))

test('the logger sees only the kind of failure, never a query, a text, an id or the token', async () => {
  const secrets = ['my-secret-query-text', 'my-secret-memory-text', 'secret-item-id']
  const log = logs()
  const echo = `echo ${TOKEN} ${secrets[0]}`
  let mode = 'error'
  const server = await startServer((req, res) => {
    if (mode === 'error') return json(res, 500, { error: echo, code: echo })
    if (mode === 'code') return json(res, 429, { error: 'x', code: 'daily_limit' })
    if (mode === 'garbage') return json(res, 200, 'not json ' + echo)
    req.socket.destroy()
  })
  try {
    const client = createClient({ url: server.url, token: TOKEN, logger: log.logger })
    for (mode of ['error', 'code', 'garbage', 'close']) {
      await client.recallDetail(secrets[0])
      await client.rememberStatus(secrets[1])
      await client.reportUsed([{ source: 's', id: secrets[2] }])
    }
    await client.recallDetail('x'.repeat(501))
    await client.reportUsed([{ source: 's' }])
    await createClient({ url: 'http://127.0.0.1:1', token: TOKEN, logger: log.logger }).recallDetail(secrets[0])
    assert.ok(log.lines.length > 10)
    const all = log.lines.join('\n')
    for (const s of [TOKEN, ...secrets]) assert.ok(!all.includes(s), s)
    assert.ok(log.lines.includes('memory recall failed: http 500 -'), 'a code that is not a plain identifier is not logged')
    assert.ok(log.lines.includes('memory remember failed: http 429 daily_limit'))
  } finally {
    await server.close()
  }
})

test('a logger that throws, or none at all, changes nothing', async () => {
  const server = await startServer((req, res) => json(res, 500, { error: 'x' }))
  try {
    const noisy = createClient({ url: server.url, token: TOKEN, logger: { warn() { throw new Error('boom') } } })
    assert.equal(await noisy.rememberStatus('x'), 'unsure')
    const silent = createClient({ url: server.url, token: TOKEN })
    assert.equal(await silent.rememberStatus('x'), 'unsure')
  } finally {
    await server.close()
  }
})

test('never rejects, whatever fetch does', async () => {
  const throwing = createClient({ url: 'http://127.0.0.1:1', token: TOKEN, fetch: () => { throw new Error('sync boom') } })
  assert.equal(await throwing.rememberStatus('x'), 'unsure')
  assert.equal(await throwing.recallDetail('x'), null)
  const rejecting = createClient({ url: 'http://127.0.0.1:1', token: TOKEN, fetch: () => Promise.reject(null) })
  assert.equal(await rejecting.reportUsed([{ source: 's', id: '1' }]), false)
  assert.equal(await rejecting.health(), null)
})

test('validContext mirrors the gateway: a plain object, 16 keys, short string keys, scalar values', () => {
  const keys = (n) => Object.fromEntries(Array.from({ length: n }, (_, i) => [`k${i}`, i]))
  for (const good of [{}, { channel: 'dsh', via: 'turn' }, { a: 1, b: 1.5, c: true, d: false, e: '' }, keys(16),
    { ['k'.repeat(64)]: 'v' }, { k: 'v'.repeat(200) }, { k: '𝒳'.repeat(200) }, Object.assign(Object.create(null), { a: 'b' })]) {
    assert.equal(validContext(good), true, JSON.stringify(good))
  }
  for (const bad of [null, undefined, 'x', 5, true, [], [1], new Map(), new (class A {})(), keys(17), { '': 'v' },
    { ['k'.repeat(65)]: 'v' }, { k: 'v'.repeat(201) }, { k: '𝒳'.repeat(201) }, { k: null }, { k: undefined }, { k: [] },
    { k: {} }, { k: NaN }, { k: Infinity }, { k: -Infinity }, { k: 1n }, { k: Symbol('s') }, { k: () => 1 }]) {
    assert.equal(validContext(bad), false, String(bad))
  }
})

test('recall and remember: a valid context goes in the body, without one the body is as it was', () =>
  withServer(usual, async (client, server) => {
    const context = { channel: 'dsh', via: 'turn', n: 2, on: true }
    await client.recallDetail('hello', { context })
    await client.recallDetail('hello')
    await client.recallDetail('hello', { context: undefined })
    await client.rememberMessages([{ role: 'user', content: 'a fact' }], { context })
    await client.rememberMessages([{ role: 'user', content: 'a fact' }])
    await client.rememberStatus('a fact', { context, time: '2026-11-17T20:15:03+09:00' })
    await client.rememberStatus('a fact')
    assert.deepEqual(server.requests.map((r) => r.json), [
      { query: 'hello', limit: 8, context },
      { query: 'hello', limit: 8 },
      { query: 'hello', limit: 8 },
      { messages: [{ role: 'user', content: 'a fact' }], context },
      { messages: [{ role: 'user', content: 'a fact' }] },
      { messages: [{ role: 'user', content: 'a fact', time: '2026-11-17T20:15:03+09:00' }], context },
      { messages: [{ role: 'user', content: 'a fact' }] },
    ])
    assert.equal(server.requests[1].raw.toString('utf8'), '{"query":"hello","limit":8}')
    assert.equal(server.requests[4].raw.toString('utf8'), '{"messages":[{"role":"user","content":"a fact"}]}')
  }))

test('an invalid context is dropped with one warning that does not show it, and the request is still sent', () =>
  withServer(usual, async (client, server, log) => {
    const secret = 'secret-label-value'
    const bad = { why: secret, nested: { x: 1 } }
    const detail = await client.recallDetail('hello', { context: bad })
    assert.deepEqual(detail?.results.length, 1)
    assert.equal(await client.rememberStatus('a fact', { context: bad }), 'saved')
    assert.equal(await client.rememberMessages([{ role: 'user', content: 'a fact' }], { context: [secret] }), 'saved')
    assert.deepEqual(server.requests.map((r) => r.json), [
      { query: 'hello', limit: 8 },
      { messages: [{ role: 'user', content: 'a fact' }] },
      { messages: [{ role: 'user', content: 'a fact' }] },
    ])
    assert.equal(log.lines.length, 3)
    assert.ok(log.lines[0].startsWith('memory recall: context dropped'))
    assert.ok(log.lines[1].startsWith('memory remember: context dropped'))
    assert.ok(!log.lines.join(String.fromCharCode(10)).includes(secret))
  }))

// ------------------------------------------------------------------ explainRecall (the trial bench)

const GOOD = { source: 'memories', id: 'm-12', found: 0.612, score: 0.58, outcome: 'delivered', stage: null, added_by: null, text: 'likes oolong', date: '2026-11-01' }

test('explainRecall: POST /v1/explain with the query, the limit and the context; the answer is cleaned and renamed', () =>
  withServer((req, res) => json(res, 200, {
    results: [], more: 2, failed: 1, busy: 0.5, stages: ['min_score', 7, 'dedupe'], candidates_cut: true,
    candidates: [
      GOOD,
      { source: 'memories', id: 'm-40', found: 0.21, score: 0.21, outcome: 'dropped', stage: 'min_score', added_by: 'linked', text: 'x', cut: true },
      { source: 'memories', id: 'm-41', found: 0.2, score: 0.2, outcome: 'over_limit', stage: 5, added_by: 3, text: 9, date: 4, cut: false },
      // not well formed: dropped
      null, 'text', [], { ...GOOD, source: 1 }, { ...GOOD, id: undefined }, { ...GOOD, found: '0.5' }, { ...GOOD, score: NaN },
      { ...GOOD, outcome: 'gone' }, { ...GOOD, outcome: undefined },
    ],
  }), async (client, server) => {
    const answer = await client.explainRecall('我喜欢喝什么茶？', { context: { channel: 'dsh', via: 'trial' } })
    assert.deepEqual(answer, {
      ok: true,
      stages: ['min_score', 'dedupe'],
      candidates: [
        { source: 'memories', id: 'm-12', found: 0.612, score: 0.58, outcome: 'delivered', stage: null, addedBy: null, text: 'likes oolong', date: '2026-11-01' },
        { source: 'memories', id: 'm-40', found: 0.21, score: 0.21, outcome: 'dropped', stage: 'min_score', addedBy: 'linked', text: 'x', cut: true },
        { source: 'memories', id: 'm-41', found: 0.2, score: 0.2, outcome: 'over_limit', stage: null, addedBy: null },
      ],
      more: 2, failed: 1, busy: 0, cut: true,
    })
    const [req] = server.requests
    assert.equal(req.method, 'POST')
    assert.equal(req.url, '/v1/explain')
    assert.equal(req.headers.authorization, `Bearer ${TOKEN}`)
    assert.deepEqual(req.json, { query: '我喜欢喝什么茶？', limit: 8, context: { channel: 'dsh', via: 'trial' } })
  }))

test('explainRecall: the limit option wins over the client limit; no context means none is sent', () =>
  withServer((req, res) => json(res, 200, { candidates: [] }), async (client, server) => {
    assert.deepEqual(await client.explainRecall('hello there', { limit: 2 }), { ok: true, stages: [], candidates: [], more: 0, failed: 0, busy: 0, cut: false })
    await client.explainRecall('hello there')
    assert.deepEqual(server.requests.map((r) => r.json), [{ query: 'hello there', limit: 2 }, { query: 'hello there', limit: 3 }])
  }, { recallLimit: 3 }))

test('explainRecall: 403, 404 and 405 are unsupported; other failures are failed; it never throws', async () => {
  for (const [status, code] of [[403, 'unsupported'], [404, 'unsupported'], [405, 'unsupported'], [401, 'failed'], [400, 'failed'], [500, 'failed'], [503, 'failed']]) {
    await withServer((req, res) => json(res, status, { error: 'x', code: 'forbidden' }), async (client) => {
      assert.deepEqual(await client.explainRecall('hello there'), { ok: false, code }, String(status))
    })
  }
  // an answer without candidates, a body that is not JSON, a server that drops the connection
  await withServer((req, res) => json(res, 200, { results: [] }), async (client) => {
    assert.deepEqual(await client.explainRecall('hello there'), { ok: false, code: 'failed' })
  })
  await withServer((req, res) => json(res, 200, 'not json'), async (client) => {
    assert.deepEqual(await client.explainRecall('hello there'), { ok: false, code: 'failed' })
  })
  await withServer((req) => req.socket.destroy(), async (client) => {
    assert.deepEqual(await client.explainRecall('hello there'), { ok: false, code: 'failed' })
  })
  const gone = createClient({ url: 'http://127.0.0.1:9', token: TOKEN })
  assert.deepEqual(await gone.explainRecall('hello there', { timeoutMs: 500 }), { ok: false, code: 'failed' })
  assert.deepEqual(await createClient({}).explainRecall('hello there'), { ok: false, code: 'failed' })
})

test('explainRecall: an empty or over-long query is not sent, and the log shows no query or memory text', () =>
  withServer((req, res) => json(res, 200, { candidates: [{ ...GOOD, text: 'secret memory text' }] }), async (client, server, log) => {
    assert.deepEqual(await client.explainRecall('   '), { ok: false, code: 'failed' })
    assert.deepEqual(await client.explainRecall(5), { ok: false, code: 'failed' })
    assert.deepEqual(await client.explainRecall('a'.repeat(501)), { ok: false, code: 'failed' })
    assert.equal(server.requests.length, 0)
    assert.ok((await client.explainRecall('a'.repeat(500))).ok)
    assert.ok(!log.lines.join('\n').includes('secret memory text'))
  }))

// ------------------------------------------------------------------ the record fields and the speaker

test('remember: channel, origin, kind, event_date and about go through when the gateway would take them', () =>
  withServer(usual, async (client, server) => {
    const full = {
      role: 'user', content: 'I moved', time: '2026-11-14T12:00:00+08:00', speaker: 'dsh:local',
      channel: 'dsh', origin: 'tool', kind: 'event', event_date: '2026-11-14', about: 'dsh:amy', extra: 'dropped',
    }
    assert.equal(await client.rememberMessages([full]), 'saved')
    const { extra, ...sent } = full
    assert.deepEqual(server.requests[0].json, { messages: [sent] })
    // null and undefined count as absent
    assert.equal(await client.rememberMessages([{ role: 'user', content: 'x', channel: null, origin: undefined, kind: null, event_date: null, about: null }]), 'saved')
    assert.deepEqual(server.requests[1].json, { messages: [{ role: 'user', content: 'x' }] })
    for (const origin of ['said', 'tool', 'curated', 'derived']) assert.equal(await client.rememberMessages([{ role: 'user', content: 'x', origin }]), 'saved', origin)
    for (const kind of ['identity', 'preference', 'event', 'plan', 'entity']) assert.equal(await client.rememberMessages([{ role: 'user', content: 'x', kind }]), 'saved', kind)
    for (const channel of ['a', 'dsh', 'a1_b.c:d-e', 'x'.repeat(64)]) assert.equal(await client.rememberMessages([{ role: 'user', content: 'x', channel }]), 'saved', channel)
    for (const event_date of ['2026-11-14', '2024-02-29', '0001-01-01', '9999-12-31']) assert.equal(await client.rememberMessages([{ role: 'user', content: 'x', event_date }]), 'saved', event_date)
    assert.equal(await client.rememberMessages([{ role: 'user', content: 'x', about: 'a'.repeat(64) }]), 'saved')
  }))

test('remember: a channel, origin, kind, event_date or about the gateway would refuse is not sent, and the call fails', () =>
  withServer(usual, async (client, server, log) => {
    const user = (extra) => [{ role: 'user', content: 'x', ...extra }]
    const bad = [
      { channel: '' }, { channel: 'Dsh' }, { channel: '-a' }, { channel: '_a' }, { channel: 'a b' }, { channel: 'x'.repeat(65) }, { channel: 'dsh\n' }, { channel: 5 }, { channel: ['dsh'] },
      { origin: 'Said' }, { origin: 'self' }, { origin: '' }, { origin: 1 },
      { kind: 'Event' }, { kind: 'rumour' }, { kind: '' }, { kind: false },
      { event_date: '2026-02-30' }, { event_date: '2023-02-29' }, { event_date: '2026-13-01' }, { event_date: '2026-00-10' }, { event_date: '2026-11-00' },
      { event_date: '2026-1-1' }, { event_date: '20261101' }, { event_date: '2026-11-14T10:00' }, { event_date: '2026-11-14 ' }, { event_date: ' 2026-11-14' }, { event_date: '0000-01-01' }, { event_date: '' }, { event_date: 20261114 },
      { about: 'a'.repeat(65) }, { about: 5 }, { about: ['x'] }, { about: {} },
    ]
    for (const extra of bad) assert.equal(await client.rememberMessages(user(extra)), 'failed', JSON.stringify(extra))
    assert.equal(server.requests.length, 0, 'nothing leaves the machine')
    assert.ok(log.lines.every((line) => /not sent: messages break the gateway/.test(line)), 'one plain warning each')
    // an over-long one does the same today
    assert.equal(await client.rememberMessages(user({ speaker: 'x'.repeat(65) })), 'failed')
  }))

test('recall and explain: the speaker goes in the body when it is a string of at most 64 characters, else the body is as it was', () =>
  withServer((req, res) => json(res, 200, req.url === '/v1/explain' ? { candidates: [] } : { results: [] }), async (client, server) => {
    const context = { channel: 'dsh', via: 'turn' }
    await client.recallDetail('hello', { speaker: 'dsh:local' })
    await client.recallDetail('hello', { speaker: 'dsh:local', context })
    await client.explainRecall('hello there', { speaker: 'dsh:local', limit: 2 })
    await client.explainRecall('hello there', { speaker: 'x'.repeat(64) })
    assert.deepEqual(server.requests.map((r) => r.json), [
      { query: 'hello', limit: 8, speaker: 'dsh:local' },
      { query: 'hello', limit: 8, speaker: 'dsh:local', context },
      { query: 'hello there', limit: 2, speaker: 'dsh:local' },
      { query: 'hello there', limit: 8, speaker: 'x'.repeat(64) },
    ])
    server.requests.length = 0
    // Not a usable speaker: left out, the call still goes out.
    for (const speaker of [undefined, null, '', 5, ['dsh:local'], 'x'.repeat(65)]) {
      await client.recallDetail('hello', { speaker })
      await client.explainRecall('hello there', { speaker })
    }
    assert.deepEqual(server.requests.map((r) => r.json), Array.from({ length: 6 }, () => [{ query: 'hello', limit: 8 }, { query: 'hello there', limit: 8 }]).flat())
    // Without the option the body is byte for byte what it was.
    server.requests.length = 0
    await client.recallDetail('hello')
    await client.explainRecall('hello there')
    assert.equal(server.requests[0].raw.toString('utf8'), '{"query":"hello","limit":8}')
    assert.equal(server.requests[1].raw.toString('utf8'), '{"query":"hello there","limit":8}')
  }))

test('rememberStatus: speaker, origin, kind and eventDate go into its one message as speaker, origin, kind and event_date', () =>
  withServer(usual, async (client, server) => {
    assert.equal(await client.rememberStatus('a fact', { time: '2026-11-17T20:15:03+09:00', speaker: 'dsh:local', origin: 'tool', kind: 'plan', eventDate: '2026-12-01' }), 'saved')
    assert.deepEqual(server.requests[0].json, {
      messages: [{ role: 'user', content: 'a fact', time: '2026-11-17T20:15:03+09:00', speaker: 'dsh:local', origin: 'tool', kind: 'plan', event_date: '2026-12-01' }],
    })
    // Only what is given; the others are absent.
    await client.rememberStatus('a fact', { speaker: 'dsh:local' })
    assert.deepEqual(server.requests[1].json, { messages: [{ role: 'user', content: 'a fact', speaker: 'dsh:local' }] })
    await client.rememberStatus('a fact', { origin: undefined, kind: 5, eventDate: null })
    assert.equal(server.requests[2].raw.toString('utf8'), '{"messages":[{"role":"user","content":"a fact"}]}')
    // A value the gateway would refuse makes the call fail, as with the messages.
    assert.equal(await client.rememberStatus('a fact', { kind: 'rumour' }), 'failed')
    assert.equal(await client.rememberStatus('a fact', { eventDate: '2026-02-30' }), 'failed')
    assert.equal(await client.rememberStatus('a fact', { speaker: 'x'.repeat(65) }), 'failed')
    assert.equal(server.requests.length, 3)
  }))

test('explainRecall: a row keeps its fields as an object of the seven known keys with string values, absent when none is left', () =>
  withServer((req, res) => json(res, 200, {
    candidates: [
      { ...GOOD, id: 'a', fields: { speaker: 'owner', about: 'amy', channel: 'dsh', audience: 'owner', origin: 'tool', event_date: '2026-10-20', kind: 'event' } },
      { ...GOOD, id: 'b', fields: { origin: 'said', kind: 5, speaker: null, unknown: 'x', event_date: ['2026-10-20'] } },
      { ...GOOD, id: 'c', fields: { kind: 7, other: 'x' } },
      { ...GOOD, id: 'd', fields: {} },
      { ...GOOD, id: 'e', fields: [] },
      { ...GOOD, id: 'f', fields: 'owner' },
      { ...GOOD, id: 'g', fields: null },
      { ...GOOD, id: 'h' },
    ],
  }), async (client) => {
    const { candidates } = await client.explainRecall('hello there')
    assert.deepEqual(candidates.map((c) => c.fields), [
      { speaker: 'owner', about: 'amy', channel: 'dsh', audience: 'owner', origin: 'tool', event_date: '2026-10-20', kind: 'event' },
      { origin: 'said' },
      undefined, undefined, undefined, undefined, undefined, undefined,
    ])
    for (const c of candidates.slice(2)) assert.ok(!('fields' in c), 'no empty object')
  }))

// ------------------------------------------------------------------ core memory: standing and markCore

const CORE_ITEM = { id: 'm1', source: 'memories', text: 'The user is called Fish', date: '2026-10-20' }

test('standing: POST /v1/standing with the speaker and the context; detail only when it is true; the answer is cleaned', () =>
  withServer((req, res) => json(res, 200, {
    day: '2026-11-28',
    core: [CORE_ITEM, { id: 'm2', source: 'memories', text: 'No date here', score: 0.9, extra: 'dropped', how: 5 }],
    secret: 'dropped',
  }), async (client, server) => {
    const context = { channel: 'dsh', via: 'core' }
    assert.deepEqual(await client.standing({ speaker: 'dsh:local', context }), {
      ok: true,
      day: '2026-11-28',
      core: [CORE_ITEM, { id: 'm2', source: 'memories', text: 'No date here' }],
    })
    const [req] = server.requests
    assert.equal(req.method, 'POST')
    assert.equal(req.url, '/v1/standing')
    assert.equal(req.headers.authorization, `Bearer ${TOKEN}`)
    assert.deepEqual(req.json, { speaker: 'dsh:local', context })
    // Without a context, or with detail false or not a boolean, the body is the plain one.
    for (const detail of [undefined, false, 'yes', 1, null]) {
      server.requests.length = 0
      await client.standing({ speaker: 'dsh:local', detail })
      assert.equal(server.requests[0].raw.toString('utf8'), '{"speaker":"dsh:local"}', String(detail))
    }
    server.requests.length = 0
    await client.standing({ speaker: 'dsh:local', context, detail: true })
    assert.deepEqual(server.requests[0].json, { speaker: 'dsh:local', context, detail: true })
  }))

test('standing: a stale answer says so; the detail keys appear only when asked and present, as leftOut, removed, characters and budget', () =>
  withServer((req, res, entry) => json(res, 200, entry.json.detail === true
    ? {
        day: '2026-11-28',
        core: [{ ...CORE_ITEM, how: 'added' }, { id: 'm3', source: 'memories', text: 'by the rule', how: 'rule' }, { id: 'm4', source: 'memories', text: 'odd how', how: 'Not Plain!' }],
        left_out: [{ id: 'm5', source: 'memories', text: 'did not fit', date: '2026-01-02', junk: 1 }, { id: '', source: 'memories', text: 'no id' }],
        removed: [{ id: 'm6', source: 'memories', text: 'taken out', date: '2026-02-03' }, { id: 'm7', source: 'memories' }, { id: 'm8', source: 'memories', text: 9 }, 'not an object'],
        characters: 61,
        budget: 800,
        rule: 'identity',
      }
    : { day: '2026-11-28', core: [CORE_ITEM], stale: true, left_out: [CORE_ITEM], characters: 5 }), async (client) => {
    assert.deepEqual(await client.standing({ speaker: 'dsh:local' }), { ok: true, day: '2026-11-28', core: [CORE_ITEM], stale: true }, 'the detail keys of an answer nobody asked them of are left out')
    assert.deepEqual(await client.standing({ speaker: 'dsh:local', detail: true }), {
      ok: true,
      day: '2026-11-28',
      core: [{ ...CORE_ITEM, how: 'added' }, { id: 'm3', source: 'memories', text: 'by the rule', how: 'rule' }, { id: 'm4', source: 'memories', text: 'odd how' }],
      leftOut: [{ id: 'm5', source: 'memories', text: 'did not fit', date: '2026-01-02' }],
      removed: [{ id: 'm6', source: 'memories', text: 'taken out', date: '2026-02-03' }, { id: 'm7', source: 'memories' }, { id: 'm8', source: 'memories' }],
      characters: 61,
      budget: 800,
      rule: 'identity',
    })
  }))

test('standing: the rule comes through in the detail answer when it is none or identity, and not otherwise', () =>
  withServer((req, res, entry) => json(res, 200, { day: '2026-11-28', core: [], rule: entry.json.speaker === 'dsh:none' ? 'none' : entry.json.speaker === 'dsh:odd' ? 'Everything' : entry.json.speaker === 'dsh:num' ? 3 : 'identity' }), async (client) => {
    assert.equal((await client.standing({ speaker: 'dsh:local', detail: true })).rule, 'identity')
    assert.equal((await client.standing({ speaker: 'dsh:none', detail: true })).rule, 'none')
    assert.equal('rule' in (await client.standing({ speaker: 'dsh:odd', detail: true })), false)
    assert.equal('rule' in (await client.standing({ speaker: 'dsh:num', detail: true })), false)
    assert.equal('rule' in (await client.standing({ speaker: 'dsh:local' })), false, 'only with detail')
  }))

test('standing: items without a text, an id or a source are dropped, dates and numbers must be well formed, and the lists are capped at 100', () => {
  const many = Array.from({ length: 130 }, (_, i) => ({ id: `m${i}`, source: 'memories', text: `fact ${i}` }))
  return withServer((req, res) => json(res, 200, {
    day: '2026-11-28',
    core: [
      { id: 'a', source: 'memories', text: 'ok', date: 20261120 }, { id: 'b', source: '', text: 'no source' }, { id: 7, source: 'memories', text: 'id is a number' },
      { id: 'c', source: 'memories' }, { id: 'd', source: 'memories', text: 5 }, null, 'text', ['x'], ...many,
    ],
    left_out: many,
    removed: many,
    characters: -1,
    budget: 12.5,
  }), async (client) => {
    const answer = await client.standing({ speaker: 'dsh:local', detail: true })
    assert.equal(answer.core.length, 100)
    assert.deepEqual(answer.core[0], { id: 'a', source: 'memories', text: 'ok' }, 'a date that is not text is left out')
    assert.equal(answer.core[1].id, 'm0', 'the broken items are gone and the rest keeps its order')
    assert.equal(answer.leftOut.length, 100)
    assert.equal(answer.removed.length, 100)
    assert.ok(!('characters' in answer) && !('budget' in answer), 'a count must be a whole number of at least 0')
  })
})

test('standing: 403, 404 and 405 are unsupported; every other failure is failed; it never rejects', async () => {
  const ask = (client) => client.standing({ speaker: 'dsh:local', timeoutMs: 1500 })
  for (const [status, code] of [[403, 'unsupported'], [404, 'unsupported'], [405, 'unsupported'], [400, 'failed'], [401, 'failed'], [429, 'failed'], [500, 'failed'], [503, 'failed']]) {
    await withServer((req, res) => json(res, status, { error: 'x', code: 'forbidden' }), async (client) => {
      assert.deepEqual(await ask(client), { ok: false, code }, String(status))
    })
  }
  for (const body of [{ day: '2026-11-28' }, { core: 'x', day: '2026-11-28' }, { core: [] }, { core: [], day: 5 }, 'not json']) {
    await withServer((req, res) => json(res, 200, body), async (client) => {
      assert.deepEqual(await ask(client), { ok: false, code: 'failed' }, JSON.stringify(body))
    })
  }
  await withServer((req, res) => json(res, 200, { day: '2026-11-28', core: [] }), async (client) => {
    assert.deepEqual(await ask(client), { ok: true, day: '2026-11-28', core: [] }, 'an empty core is an answer')
  })
  await withServer((req) => req.socket.destroy(), async (client) => {
    assert.deepEqual(await ask(client), { ok: false, code: 'failed' })
  })
  assert.deepEqual(await ask(createClient({ url: 'http://127.0.0.1:9', token: TOKEN })), { ok: false, code: 'failed' })
  assert.deepEqual(await createClient({}).standing({ speaker: 'dsh:local' }), { ok: false, code: 'failed' })
  assert.deepEqual(await createClient({ url: 'http://127.0.0.1:9', token: TOKEN }).standing(), { ok: false, code: 'failed' }, 'no options at all')
})

test('standing: no speaker, or one the gateway would refuse, is not sent; a slow answer and an aborted signal are failed', () =>
  withServer((req, res) => setTimeout(() => json(res, 200, { day: '2026-11-28', core: [] }), 300), async (client, server) => {
    for (const speaker of [undefined, null, '', 5, ['dsh:local'], 'x'.repeat(65)]) {
      assert.deepEqual(await client.standing({ speaker }), { ok: false, code: 'failed' }, String(speaker))
    }
    assert.equal(server.requests.length, 0)
    assert.deepEqual(await client.standing({ speaker: 'x'.repeat(64), timeoutMs: 5000 }), { ok: true, day: '2026-11-28', core: [] })
    assert.deepEqual(await client.standing({ speaker: 'dsh:local', timeoutMs: 50 }), { ok: false, code: 'failed' })
    const controller = new AbortController()
    controller.abort()
    assert.deepEqual(await client.standing({ speaker: 'dsh:local', signal: controller.signal }), { ok: false, code: 'failed' })
    // A context over the gateway's limits is dropped with a warning, and the call still goes out (as for a recall).
    const before = server.requests.length
    assert.equal((await client.standing({ speaker: 'dsh:local', context: { a: 'x'.repeat(201) }, timeoutMs: 5000 })).ok, true)
    assert.deepEqual(server.requests[before].json, { speaker: 'dsh:local' })
  }))

test('standing: the log shows kinds only, never a memory text, an id, an account or the token', () =>
  withServer((req, res, entry) => json(res, entry.json.detail ? 500 : 200, { day: '2026-11-28', core: [{ id: 'secret-id-77', source: 'memories', text: 'secret core text' }], code: 'busy' }), async (client, server, log) => {
    await client.standing({ speaker: 'dsh:secret-account' })
    await client.standing({ speaker: 'dsh:secret-account', detail: true })
    await client.standing({ speaker: 'x'.repeat(65) })
    const shown = log.lines.join('\n')
    assert.ok(shown.includes('http 500 busy'))
    for (const word of ['secret core text', 'secret-id-77', 'secret-account', TOKEN]) assert.ok(!shown.includes(word), word)
  }))

test('markCore: POST /v1/standing/core with the speaker and the cleaned entries; the answer is the number of changed marks', () =>
  withServer((req, res) => json(res, 200, { status: 'ok', changed: 2 }), async (client, server) => {
    const entries = [{ source: 'memories', id: 'm1', mark: 'add', text: 'dropped' }, { source: 'memories', id: 'm2', mark: 'remove' }, { source: 'memories', id: 'm3', mark: 'none' }]
    assert.deepEqual(await client.markCore(entries, { speaker: 'dsh:local' }), { ok: true, changed: 2 })
    const [req] = server.requests
    assert.equal(req.method, 'POST')
    assert.equal(req.url, '/v1/standing/core')
    assert.equal(req.headers.authorization, `Bearer ${TOKEN}`)
    assert.deepEqual(req.json, { speaker: 'dsh:local', set: [{ source: 'memories', id: 'm1', mark: 'add' }, { source: 'memories', id: 'm2', mark: 'remove' }, { source: 'memories', id: 'm3', mark: 'none' }] })
    assert.deepEqual(await client.markCore(Array.from({ length: 20 }, (_, i) => ({ source: 's', id: `${i}`, mark: 'add' })), { speaker: 'dsh:local' }), { ok: true, changed: 2 })
    assert.deepEqual(await client.markCore([{ source: 's'.repeat(128), id: 'i'.repeat(512), mark: 'none' }], { speaker: 'dsh:local' }), { ok: true, changed: 2 })
  }))

test("markCore: 403, 404 and 405 for the route are unsupported, the gateway's 404 unknown_memory is unknown, everything else is failed", async () => {
  const one = [{ source: 'memories', id: 'm1', mark: 'add' }]
  const ask = (client) => client.markCore(one, { speaker: 'dsh:local', timeoutMs: 1500 })
  const cases = [
    [403, 'forbidden', 'unsupported'], [403, 'bad_set', 'unsupported'], [404, 'not_found', 'unsupported'], [404, null, 'unsupported'], [405, 'method_not_allowed', 'unsupported'],
    [404, 'unknown_memory', 'unknown'],
    [400, 'bad_set', 'failed'], [400, 'bad_json', 'failed'], [401, 'unauthorized', 'failed'], [429, 'rate_limited', 'failed'], [500, 'internal', 'failed'], [503, 'unavailable', 'failed'], [504, 'timeout', 'failed'],
  ]
  for (const [status, code, expected] of cases) {
    await withServer((req, res) => json(res, status, code === null ? 'not json' : { error: 'x', code }), async (client) => {
      assert.deepEqual(await ask(client), { ok: false, code: expected }, `${status} ${code}`)
    })
  }
  for (const body of [{ status: 'ok' }, { status: 'ok', changed: -1 }, { status: 'ok', changed: 1.5 }, { status: 'ok', changed: '2' }, { status: 'ok', changed: true }, { status: 'no', changed: 1 }, 'not json']) {
    await withServer((req, res) => json(res, 200, body), async (client) => {
      assert.deepEqual(await ask(client), { ok: false, code: 'failed' }, JSON.stringify(body))
    })
  }
  await withServer((req, res) => json(res, 200, { status: 'ok', changed: 0 }), async (client) => {
    assert.deepEqual(await ask(client), { ok: true, changed: 0 }, '0 is an answer: they were set already')
  })
  await withServer((req) => req.socket.destroy(), async (client) => {
    assert.deepEqual(await ask(client), { ok: false, code: 'failed' })
  })
  assert.deepEqual(await ask(createClient({ url: 'http://127.0.0.1:9', token: TOKEN })), { ok: false, code: 'failed' })
  assert.deepEqual(await createClient({}).markCore(one, { speaker: 'dsh:local' }), { ok: false, code: 'failed' })
  assert.deepEqual(await createClient({ url: 'http://127.0.0.1:9', token: TOKEN }).markCore(), { ok: false, code: 'failed' }, 'no arguments at all')
})

test('markCore: a list or an entry the gateway would refuse is not sent', () =>
  withServer((req, res) => json(res, 200, { status: 'ok', changed: 1 }), async (client, server, log) => {
    const good = { source: 'memories', id: 'm1', mark: 'add' }
    const bad = [
      [], [good, ...Array.from({ length: 20 }, () => good)], 'text', null, undefined, { 0: good, length: 1 },
      [null], ['x'], [{ ...good, source: '' }], [{ ...good, source: 5 }], [{ ...good, id: '' }], [{ ...good, id: 5 }], [{ ...good, mark: 'delete' }], [{ ...good, mark: undefined }], [{ source: 'memories', id: 'm1' }],
      [{ ...good, source: 's'.repeat(129) }], [{ ...good, id: 'i'.repeat(513) }], [good, { ...good, mark: 'ADD' }],
    ]
    for (const entries of bad) assert.deepEqual(await client.markCore(entries, { speaker: 'dsh:local' }), { ok: false, code: 'failed' }, JSON.stringify(entries)?.slice(0, 60))
    for (const speaker of [undefined, null, '', 5, 'x'.repeat(65)]) assert.deepEqual(await client.markCore([good], { speaker }), { ok: false, code: 'failed' }, String(speaker))
    assert.equal(server.requests.length, 0, 'nothing leaves the machine')
    assert.ok(log.lines.every((line) => /^memory core-mark not sent: /.test(line)), 'one plain warning each')
    const controller = new AbortController()
    controller.abort()
    assert.deepEqual(await client.markCore([good], { speaker: 'dsh:local', signal: controller.signal }), { ok: false, code: 'failed' })
    assert.equal(server.requests.length, 0)
  }))

test('markCore: the log shows kinds only, never an id, a source, an account or the token', () =>
  withServer((req, res) => json(res, 404, { error: 'unknown', code: 'unknown_memory' }), async (client, server, log) => {
    assert.deepEqual(await client.markCore([{ source: 'secret-source', id: 'secret-id-88', mark: 'add' }], { speaker: 'dsh:secret-account' }), { ok: false, code: 'unknown' })
    assert.deepEqual(await client.markCore([{ source: 'secret-source', id: 'secret-id-88', mark: 'bad' }], { speaker: 'dsh:secret-account' }), { ok: false, code: 'failed' })
    const shown = log.lines.join('\n')
    assert.ok(shown.includes('http 404 unknown_memory'))
    for (const word of ['secret-source', 'secret-id-88', 'secret-account', TOKEN]) assert.ok(!shown.includes(word), word)
  }))

// ------------------------------------------------------------------ the owner's view of stored memories: listMemories, getMemory, setCues

const LISTED = { source: 'memories', id: 'm-1', text: 'Lives in Hangzhou', length: 17, date: '2026-12-01', fields: { kind: 'event', event_date: '2026-11-30' }, cues: ['home town', 'West Lake'] }
const STORE = { source: 'memories', count: 2, listable: true, cues: true }

test('listMemories: POST /v1/memories/list with the speaker and only the keys that were given; the answer keeps the documented keys', () =>
  withServer((req, res) => json(res, 200, {
    memories: [
      LISTED,
      { source: 'memories', id: 'm-2', text: 'Long one', length: 900, cut: true, secret: 'dropped', fields: { speaker: 'dsh:local', junk: 'dropped', kind: 5 }, cues: ['  tea  ', 'tea', '', 'x'.repeat(61), 7] },
      { source: 'memories', id: 'm-3', text: 'Plain', length: 5, date: 7, fields: {}, cues: [] },
    ],
    total: 57, offset: 20, stores: [STORE, { source: 'other', count: null, listable: false, cues: false, extra: 1 }], secret: 'dropped',
  }), async (client, server) => {
    assert.deepEqual(await client.listMemories({ speaker: 'dsh:local' }), {
      ok: true,
      memories: [
        { ...LISTED, cut: false },
        { source: 'memories', id: 'm-2', text: 'Long one', length: 900, cut: true, fields: { speaker: 'dsh:local' }, cues: ['tea'] },
        { source: 'memories', id: 'm-3', text: 'Plain', length: 5, cut: false },
      ],
      total: 57,
      offset: 20,
      stores: [STORE, { source: 'other', count: null, listable: false, cues: false }],
    })
    const [req] = server.requests
    assert.equal(req.method, 'POST')
    assert.equal(req.url, '/v1/memories/list')
    assert.equal(req.headers.authorization, `Bearer ${TOKEN}`)
    assert.equal(req.raw.toString('utf8'), '{"speaker":"dsh:local"}', 'offset and limit are the gateway’s own defaults when not given')
    server.requests.length = 0
    await client.listMemories({ speaker: 'dsh:local', source: 'memories', query: '  杭州 ', offset: 40, limit: 50 })
    assert.deepEqual(server.requests[0].json, { speaker: 'dsh:local', source: 'memories', query: '杭州', offset: 40, limit: 50 })
    assert.ok(server.requests[0].raw.includes(Buffer.from('杭州')), 'UTF-8 as it is')
    server.requests.length = 0
    for (const query of [undefined, null, '', '   \n ']) {
      await client.listMemories({ speaker: 'dsh:local', query, source: undefined, offset: 0 })
      assert.deepEqual(server.requests.pop().json, { speaker: 'dsh:local', offset: 0 }, `query ${JSON.stringify(query)} is no key at all`)
    }
  }))

test('listMemories: an answer that is not well formed is failed; an empty list is an answer', async () => {
  const bad = [
    {}, { memories: [], total: 0 }, { memories: 'x', total: 0, offset: 0, stores: [] }, { memories: [], total: -1, offset: 0, stores: [] }, { memories: [], total: 1.5, offset: 0, stores: [] },
    { memories: [], total: '3', offset: 0, stores: [] }, { memories: [], total: 0, offset: -1, stores: [] }, { memories: [], total: 0, offset: 0, stores: 'x' }, 'not json',
  ]
  for (const body of bad) {
    await withServer((req, res) => json(res, 200, body), async (client) => {
      assert.deepEqual(await client.listMemories({ speaker: 'dsh:local' }), { ok: false, code: 'failed' }, JSON.stringify(body))
    })
  }
  await withServer((req, res) => json(res, 200, {
    memories: [null, 'x', {}, { source: 'm', id: 'a' }, { source: '', id: 'a', text: 't', length: 1 }, { source: 'm', id: '', text: 't', length: 1 }, { source: 'm', id: 'ok', text: 't' }, { source: 'm', id: 'b', text: 5, length: 1 }],
    total: 8, offset: 0, stores: [null, 'x', { count: 1, listable: true, cues: true }, { source: 'm', count: -1, listable: 'yes', cues: 1 }],
  }), async (client) => {
    assert.deepEqual(await client.listMemories({ speaker: 'dsh:local' }), {
      ok: true,
      memories: [{ source: 'm', id: 'ok', text: 't', length: 1, cut: false }],
      total: 8, offset: 0,
      stores: [{ source: 'm', count: null, listable: false, cues: false }],
    }, 'a row without a source, id or text is dropped; a missing length is the length of the text; a store the plugin cannot rely on is read as one that lists and keeps nothing')
  })
  await withServer((req, res) => json(res, 200, { memories: [], total: 0, offset: 0, stores: [] }), async (client) => {
    assert.deepEqual(await client.listMemories({ speaker: 'dsh:local' }), { ok: true, memories: [], total: 0, offset: 0, stores: [] })
  })
})

test("listMemories: 403, 404 and 405 are unsupported, everything else is failed, and a lost connection never throws", async () => {
  const cases = [[403, 'forbidden', 'unsupported'], [404, 'not_found', 'unsupported'], [405, 'method_not_allowed', 'unsupported'], [400, 'bad_query', 'failed'], [401, 'unauthorized', 'failed'], [429, 'rate_limited', 'failed'], [500, 'internal', 'failed'], [503, 'unavailable', 'failed']]
  for (const [status, code, expected] of cases) {
    await withServer((req, res) => json(res, status, { error: 'x', code }), async (client) => {
      assert.deepEqual(await client.listMemories({ speaker: 'dsh:local', timeoutMs: 1500 }), { ok: false, code: expected }, `${status} ${code}`)
    })
  }
  await withServer((req) => req.socket.destroy(), async (client) => {
    assert.deepEqual(await client.listMemories({ speaker: 'dsh:local', timeoutMs: 1500 }), { ok: false, code: 'failed' })
  })
  assert.deepEqual(await createClient({}).listMemories({ speaker: 'dsh:local' }), { ok: false, code: 'failed' })
  assert.deepEqual(await createClient({ url: 'http://127.0.0.1:9', token: TOKEN }).listMemories(), { ok: false, code: 'failed' }, 'no arguments at all')
})

test('listMemories: a request the gateway would refuse is not sent', () =>
  withServer((req, res) => json(res, 200, { memories: [], total: 0, offset: 0, stores: [] }), async (client, server, log) => {
    const refused = [
      { speaker: undefined }, { speaker: '' }, { speaker: 5 }, { speaker: 'x'.repeat(65) },
      { source: '' }, { source: 5 }, { source: 's'.repeat(129) },
      { query: 5 }, { query: 'q'.repeat(201) }, { query: ' ' + 'q'.repeat(201) },
      { offset: -1 }, { offset: 1.5 }, { offset: '1' }, { offset: true }, { offset: 1000001 },
      { limit: 0 }, { limit: 51 }, { limit: 2.5 }, { limit: '5' }, { limit: true },
    ]
    for (const extra of refused) assert.deepEqual(await client.listMemories({ speaker: 'dsh:local', ...extra }), { ok: false, code: 'failed' }, JSON.stringify(extra))
    assert.equal(server.requests.length, 0, 'nothing leaves the machine')
    assert.ok(log.lines.every((line) => /^memory list not sent: /.test(line)), 'one plain warning each')
    for (const extra of [{ source: 's'.repeat(128) }, { query: 'q'.repeat(200) }, { query: '茶'.repeat(200) }, { offset: 1000000 }, { limit: 1 }, { limit: 50 }]) {
      assert.equal((await client.listMemories({ speaker: 'dsh:local', ...extra })).ok, true, JSON.stringify(extra).slice(0, 40))
    }
    const controller = new AbortController()
    controller.abort()
    server.requests.length = 0
    assert.deepEqual(await client.listMemories({ speaker: 'dsh:local', signal: controller.signal }), { ok: false, code: 'failed' })
    assert.equal(server.requests.length, 0)
  }))

test('listMemories: the log shows kinds only, never a query, a source, an account or the token', () =>
  withServer((req, res) => json(res, 503, { error: 'x', code: 'unavailable' }), async (client, server, log) => {
    assert.deepEqual(await client.listMemories({ speaker: 'dsh:secret-account', source: 'secret-source', query: 'secret query' }), { ok: false, code: 'failed' })
    assert.deepEqual(await client.listMemories({ speaker: 'dsh:secret-account', query: 'secret query '.repeat(30) }), { ok: false, code: 'failed' })
    const shown = log.lines.join('\n')
    assert.ok(shown.includes('http 503 unavailable'))
    for (const word of ['secret-account', 'secret-source', 'secret query', TOKEN]) assert.ok(!shown.includes(word), word)
  }))

const WHOLE = { source: 'memories', id: 'm-1', text: 'Lives in Hangzhou, near the lake', length: 32, date: '2026-12-01', fields: { kind: 'event' }, cues: ['home town'] }

test('getMemory: POST /v1/memories/get with the speaker, source and id; the answer keeps the documented keys and has no cut', () =>
  withServer((req, res) => json(res, 200, { memory: { ...WHOLE, cut: true, secret: 'dropped' }, secret: 'dropped' }), async (client, server) => {
    assert.deepEqual(await client.getMemory({ speaker: 'dsh:local', source: 'memories', id: 'm-1' }), { ok: true, memory: WHOLE })
    const [req] = server.requests
    assert.equal(req.method, 'POST')
    assert.equal(req.url, '/v1/memories/get')
    assert.equal(req.headers.authorization, `Bearer ${TOKEN}`)
    assert.deepEqual(req.json, { speaker: 'dsh:local', source: 'memories', id: 'm-1' })
    assert.deepEqual(await client.getMemory({ speaker: 'dsh:local', source: 's'.repeat(128), id: '茶'.repeat(512) }), { ok: true, memory: WHOLE }, 'the limits themselves are fine, in code points')
  }))

test("getMemory: the gateway's 404 unknown_memory is unknown, 403, 404 and 405 of the route are unsupported, the rest failed", async () => {
  const ask = (client) => client.getMemory({ speaker: 'dsh:local', source: 'memories', id: 'm-1', timeoutMs: 1500 })
  const cases = [[404, 'unknown_memory', 'unknown'], [403, 'forbidden', 'unsupported'], [404, 'not_found', 'unsupported'], [404, null, 'unsupported'], [405, 'method_not_allowed', 'unsupported'], [400, 'bad_id', 'failed'], [401, 'unauthorized', 'failed'], [500, 'internal', 'failed'], [503, 'unavailable', 'failed']]
  for (const [status, code, expected] of cases) {
    await withServer((req, res) => json(res, status, code === null ? 'not json' : { error: 'x', code }), async (client) => {
      assert.deepEqual(await ask(client), { ok: false, code: expected }, `${status} ${code}`)
    })
  }
  for (const body of [{}, { memory: null }, { memory: [] }, { memory: 'x' }, { memory: { source: 'memories', id: 'm-1' } }, { memory: { source: 'memories', id: 'm-1', text: 5 } }, { memory: { id: 'm-1', text: 't' } }, 'not json']) {
    await withServer((req, res) => json(res, 200, body), async (client) => {
      assert.deepEqual(await ask(client), { ok: false, code: 'failed' }, JSON.stringify(body))
    })
  }
  await withServer((req) => req.socket.destroy(), async (client) => {
    assert.deepEqual(await ask(client), { ok: false, code: 'failed' })
  })
  assert.deepEqual(await createClient({}).getMemory({ speaker: 'dsh:local', source: 'memories', id: 'm-1' }), { ok: false, code: 'failed' })
  assert.deepEqual(await createClient({ url: 'http://127.0.0.1:9', token: TOKEN }).getMemory(), { ok: false, code: 'failed' }, 'no arguments at all')
})

test('getMemory: a request the gateway would refuse is not sent, and the log shows kinds only', () =>
  withServer((req, res) => json(res, 404, { error: 'x', code: 'unknown_memory' }), async (client, server, log) => {
    const good = { speaker: 'dsh:secret-account', source: 'secret-source', id: 'secret-id-88' }
    const refused = [{ speaker: undefined }, { speaker: '' }, { speaker: 'x'.repeat(65) }, { source: '' }, { source: 5 }, { source: 's'.repeat(129) }, { id: '' }, { id: 5 }, { id: undefined }, { id: 'i'.repeat(513) }]
    for (const extra of refused) assert.deepEqual(await client.getMemory({ ...good, ...extra }), { ok: false, code: 'failed' }, JSON.stringify(extra))
    assert.equal(server.requests.length, 0, 'nothing leaves the machine')
    assert.ok(log.lines.every((line) => /^memory get not sent: /.test(line)))
    assert.deepEqual(await client.getMemory(good), { ok: false, code: 'unknown' })
    const shown = log.lines.join('\n')
    assert.ok(shown.includes('http 404 unknown_memory'))
    for (const word of ['secret-source', 'secret-id-88', 'secret-account', TOKEN]) assert.ok(!shown.includes(word), word)
  }))

test('setCues: POST /v1/memories/cues with the cleaned list; the answer is the cues now stored, an empty list removes them', () =>
  withServer((req, res, entry) => json(res, 200, { status: 'ok', cues: entry.json.cues }), async (client, server) => {
    assert.deepEqual(await client.setCues({ speaker: 'dsh:local', source: 'memories', id: 'm-1', cues: ['  rain  ', 'umbrella', 'rain'] }), { ok: true, cues: ['rain', 'umbrella'] })
    const [req] = server.requests
    assert.equal(req.method, 'POST')
    assert.equal(req.url, '/v1/memories/cues')
    assert.equal(req.headers.authorization, `Bearer ${TOKEN}`)
    assert.deepEqual(req.json, { speaker: 'dsh:local', source: 'memories', id: 'm-1', cues: ['rain', 'umbrella'] })
    assert.deepEqual(await client.setCues({ speaker: 'dsh:local', source: 'memories', id: 'm-1', cues: [] }), { ok: true, cues: [] })
    assert.deepEqual(server.requests[1].json.cues, [], 'an empty list is sent: it removes the cues')
    const six = ['a', 'b', 'c', 'd', 'e', '茶'.repeat(60)]
    assert.deepEqual(await client.setCues({ speaker: 'dsh:local', source: 's'.repeat(128), id: 'i'.repeat(512), cues: six }), { ok: true, cues: six })
  }))

test("setCues: the gateway's 404 unknown_memory is unknown, its 409 unsupported is cannot, 403, 404 and 405 of the route are unsupported, the rest failed", async () => {
  const ask = (client) => client.setCues({ speaker: 'dsh:local', source: 'memories', id: 'm-1', cues: ['a'], timeoutMs: 1500 })
  const cases = [
    [404, 'unknown_memory', 'unknown'], [409, 'unsupported', 'cannot'],
    [403, 'forbidden', 'unsupported'], [404, 'not_found', 'unsupported'], [404, null, 'unsupported'], [405, 'method_not_allowed', 'unsupported'],
    [409, 'something_else', 'failed'], [400, 'bad_cues', 'failed'], [401, 'unauthorized', 'failed'], [500, 'internal', 'failed'], [502, 'backend_unavailable', 'failed'], [503, 'busy', 'failed'],
  ]
  for (const [status, code, expected] of cases) {
    await withServer((req, res) => json(res, status, code === null ? 'not json' : { error: 'x', code }), async (client) => {
      assert.deepEqual(await ask(client), { ok: false, code: expected }, `${status} ${code}`)
    })
  }
  for (const body of [{}, { status: 'no', cues: [] }, { status: 'ok' }, { status: 'ok', cues: 'x' }, 'not json']) {
    await withServer((req, res) => json(res, 200, body), async (client) => {
      assert.deepEqual(await ask(client), { ok: false, code: 'failed' }, JSON.stringify(body))
    })
  }
  await withServer((req, res) => json(res, 200, { status: 'ok', cues: ['kept', 5, '', 'kept'] }), async (client) => {
    assert.deepEqual(await ask(client), { ok: true, cues: ['kept'] }, 'the answer is cleaned the way the page may rely on it')
  })
  await withServer((req) => req.socket.destroy(), async (client) => {
    assert.deepEqual(await ask(client), { ok: false, code: 'failed' })
  })
  assert.deepEqual(await createClient({}).setCues({ speaker: 'dsh:local', source: 'memories', id: 'm-1', cues: [] }), { ok: false, code: 'failed' })
  assert.deepEqual(await createClient({ url: 'http://127.0.0.1:9', token: TOKEN }).setCues(), { ok: false, code: 'failed' }, 'no arguments at all')
})

test('setCues: a list the gateway would refuse is not sent, and nothing unusable is cut away behind the caller’s back', () =>
  withServer((req, res) => json(res, 200, { status: 'ok', cues: [] }), async (client, server, log) => {
    const good = { speaker: 'dsh:secret-account', source: 'secret-source', id: 'secret-id-88', cues: ['secret cue'] }
    const refused = [
      { speaker: undefined }, { speaker: '' }, { speaker: 'x'.repeat(65) }, { source: '' }, { source: 's'.repeat(129) }, { source: 5 }, { id: '' }, { id: 'i'.repeat(513) }, { id: 5 },
      { cues: undefined }, { cues: null }, { cues: 'secret cue' }, { cues: { 0: 'a', length: 1 } },
      { cues: ['a', 'b', 'c', 'd', 'e', 'f', 'g'] }, { cues: [5] }, { cues: ['ok', null] }, { cues: [''] }, { cues: ['   '] },
      { cues: ['x'.repeat(61)] }, { cues: ['fine', 'x'.repeat(61)] }, { cues: ['two\nlines'] }, { cues: ['fine', 'a b'] },
    ]
    for (const extra of refused) assert.deepEqual(await client.setCues({ ...good, ...extra }), { ok: false, code: 'failed' }, JSON.stringify(extra))
    assert.equal(server.requests.length, 0, 'nothing leaves the machine: a list that cleans to nothing never erases the cues')
    assert.ok(log.lines.every((line) => /^memory cues not sent: /.test(line)))
    const controller = new AbortController()
    controller.abort()
    assert.deepEqual(await client.setCues({ ...good, signal: controller.signal }), { ok: false, code: 'failed' })
    assert.equal(server.requests.length, 0)
    const shown = log.lines.join('\n')
    for (const word of ['secret-source', 'secret-id-88', 'secret-account', 'secret cue', TOKEN]) assert.ok(!shown.includes(word), word)
  }))

test('setCues: a failed answer logs a kind only', () =>
  withServer((req, res) => json(res, 409, { error: 'x', code: 'unsupported' }), async (client, server, log) => {
    assert.deepEqual(await client.setCues({ speaker: 'dsh:secret-account', source: 'secret-source', id: 'secret-id-88', cues: ['secret cue'] }), { ok: false, code: 'cannot' })
    const shown = log.lines.join('\n')
    assert.ok(shown.includes('http 409 unsupported'))
    for (const word of ['secret-source', 'secret-id-88', 'secret-account', 'secret cue', TOKEN]) assert.ok(!shown.includes(word), word)
  }))

// ------------------------------------------------------------------ excerpts of long memories

test('recall: an excerpt of three non-negative integers survives, a malformed one is dropped and the item stays', () => {
  const piece = { start: 600, end: 1200, of: 4100 }
  return withServer((req, res) => json(res, 200, {
    results: [
      { id: 'a', source: 'core', text: 'piece', score: 0.9, excerpt: piece },
      { id: 'b', source: 'core', text: 'whole', score: 0.8 },
      { id: 'c', source: 'core', text: 'extra keys', excerpt: { ...piece, note: 'x' } },
      { id: 'd', text: 'string', excerpt: { start: '0', end: 600, of: 4100 } },
      { id: 'e', text: 'negative', excerpt: { start: -1, end: 600, of: 4100 } },
      { id: 'f', text: 'fraction', excerpt: { start: 0, end: 600.5, of: 4100 } },
      { id: 'g', text: 'missing', excerpt: { start: 0, end: 600 } },
      { id: 'h', text: 'array', excerpt: [0, 600, 4100] },
      { id: 'i', text: 'null', excerpt: null },
      { id: 'j', text: 'text', excerpt: 'yes' },
      { id: 'k', text: 'zero', excerpt: { start: 0, end: 0, of: 0 } },
    ],
  }), async (client) => {
    const { results } = await client.recallDetail('x')
    assert.deepEqual(results[0], { id: 'a', source: 'core', text: 'piece', score: 0.9, excerpt: piece })
    assert.deepEqual(results[1], { id: 'b', source: 'core', text: 'whole', score: 0.8 })
    assert.deepEqual(results[2].excerpt, piece)
    for (const r of results.slice(3, 10)) assert.ok(!('excerpt' in r), r.id)
    assert.deepEqual(results[10].excerpt, { start: 0, end: 0, of: 0 })
    assert.equal(results.length, 11)
  })
})

test('explainRecall: a delivered candidate that is an excerpt keeps it, a malformed one loses it', () =>
  withServer((req, res) => json(res, 200, {
    candidates: [
      { ...GOOD, excerpt: { start: 2210, end: 2790, of: 4100 } },
      { ...GOOD, id: 'm-13', excerpt: { start: 2210, end: 2790 } },
      { ...GOOD, id: 'm-14', excerpt: 'x' },
      { ...GOOD, id: 'm-15' },
    ],
  }), async (client) => {
    const { candidates } = await client.explainRecall('hello there')
    assert.deepEqual(candidates[0].excerpt, { start: 2210, end: 2790, of: 4100 })
    for (const c of candidates.slice(1)) assert.ok(!('excerpt' in c), c.id)
  }))

// ------------------------------------------------------------------ recall cues

test('cleanCues: a list of strings is trimmed, repeats dropped, the first six kept', () => {
  assert.deepEqual(cleanCues(['hot weather']), ['hot weather'])
  assert.deepEqual(cleanCues(['  hot weather  ', '\tsweet after work\n']), ['hot weather', 'sweet after work'])
  assert.deepEqual(cleanCues(['a', 'b', 'a', 'c', 'b']), ['a', 'b', 'c'], 'an exact repeat of an earlier cue goes, the first stays')
  assert.deepEqual(cleanCues(['A', 'a']), ['A', 'a'], 'only an exact repeat')
  assert.deepEqual(cleanCues(['1', '2', '3', '4', '5', '6', '7', '8']), ['1', '2', '3', '4', '5', '6'], 'at most six, the first six')
  assert.deepEqual(cleanCues(['1', '1', '2', '3', '4', '5', '6', '7']), ['1', '2', '3', '4', '5', '6'], 'repeats go before the count')
  assert.deepEqual(cleanCues(['天气很热', '下班后想吃点甜的']), ['天气很热', '下班后想吃点甜的'])
  const input = [' x ']
  const out = cleanCues(input)
  assert.notEqual(out, input)
  assert.deepEqual(input, [' x '], 'the argument is not changed')
})

test('cleanCues: the length counts characters, 1 to 60 after trimming', () => {
  assert.deepEqual(cleanCues(['a'.repeat(60)]), ['a'.repeat(60)])
  assert.deepEqual(cleanCues(['a'.repeat(61)]), [])
  assert.deepEqual(cleanCues(['  ' + 'a'.repeat(60) + '  ']), ['a'.repeat(60)], 'counted after trimming')
  assert.deepEqual(cleanCues(['天'.repeat(60)]), ['天'.repeat(60)])
  assert.deepEqual(cleanCues(['😀'.repeat(60)]), ['😀'.repeat(60)], 'a character outside the basic plane is one')
  assert.deepEqual(cleanCues(['😀'.repeat(61)]), [])
  assert.deepEqual(cleanCues(['']), [])
  assert.deepEqual(cleanCues(['   ', '\n\t']), [])
})

test('cleanCues: a cue with a line break inside, a non-string, or a non-list is dropped; the rest stays', () => {
  assert.deepEqual(cleanCues(['two\nlines', 'fine']), ['fine'])
  for (const br of ['\r', '\r\n', '\v', '\f', '\x1c', '\x1d', '\x1e', '\x85', String.fromCharCode(0x2028), String.fromCharCode(0x2029)]) assert.deepEqual(cleanCues([`a${br}b`, 'ok']), ['ok'], JSON.stringify(br))
  assert.deepEqual(cleanCues([5, null, undefined, {}, ['x'], true, 'kept']), ['kept'])
  for (const value of [undefined, null, 'hot weather', 7, true, {}, { 0: 'a', length: 1 }, () => ['a']]) assert.deepEqual(cleanCues(value), [], String(typeof value))
  assert.deepEqual(cleanCues([]), [])
  assert.deepEqual(cleanCues(['a\nb', 'c\nd']), [], 'nothing usable is an empty list')
  // An unusable cue does not take a place among the six.
  assert.deepEqual(cleanCues(['x\ny', 'a', 'b', 'c', 'd', 'e', 'f', 'g']), ['a', 'b', 'c', 'd', 'e', 'f'])
})

test('rememberStatus: cues go into its message as cues, cleaned; none left means no cues key', () =>
  withServer(usual, async (client, server) => {
    assert.equal(await client.rememberStatus('a fact', { origin: 'tool', cues: ['  hot weather ', 'walking past a shop', 'hot weather'] }), 'saved')
    assert.deepEqual(server.requests[0].json, { messages: [{ role: 'user', content: 'a fact', origin: 'tool', cues: ['hot weather', 'walking past a shop'] }] })
    // Seven usable cues: the first six, so that the gateway does not refuse the whole list.
    await client.rememberStatus('a fact', { cues: ['1', '2', '3', '4', '5', '6', '7'] })
    assert.deepEqual(server.requests[1].json.messages[0].cues, ['1', '2', '3', '4', '5', '6'])
    // Anything unusable is dropped and the memory is still saved, without the key.
    for (const cues of [undefined, null, [], [''], ['a\nb'], [7], 'hot weather', 5, {}]) {
      const before = server.requests.length
      assert.equal(await client.rememberStatus('a fact', { cues }), 'saved', JSON.stringify(cues))
      assert.equal(server.requests[before].raw.toString('utf8'), '{"messages":[{"role":"user","content":"a fact"}]}', JSON.stringify(cues))
    }
    // With the time and fields too, cues come last; the other keys keep their place.
    await client.rememberStatus('a fact', { time: '2026-11-17T20:15:03+09:00', speaker: 'dsh:local', origin: 'tool', kind: 'plan', eventDate: '2026-12-01', cues: ['x'] })
    assert.equal(
      server.requests.at(-1).raw.toString('utf8'),
      '{"messages":[{"role":"user","content":"a fact","time":"2026-11-17T20:15:03+09:00","speaker":"dsh:local","origin":"tool","event_date":"2026-12-01","kind":"plan","cues":["x"]}]}',
    )
  }))

test('explainRecall: a row found through a cue carries via "cue"; any other value is not kept', () =>
  withServer((req, res) => json(res, 200, {
    results: [], more: 0, failed: 0, busy: 0, stages: [],
    candidates: [
      { ...GOOD, via: 'cue' },
      { ...GOOD, id: 'm-13', via: 'text' },
      { ...GOOD, id: 'm-14', via: 'Cue' },
      { ...GOOD, id: 'm-15', via: ['cue'] },
      { ...GOOD, id: 'm-16', via: null },
      { ...GOOD, id: 'm-17' },
    ],
  }), async (client) => {
    const { candidates } = await client.explainRecall('hello there')
    assert.equal(candidates[0].via, 'cue')
    for (const c of candidates.slice(1)) assert.ok(!('via' in c), c.id)
    assert.equal(candidates.length, 6)
  }))

// ------------------------------------------------------------------ replaced memories

test('rememberStatus: opts.replaces is sent as the message "replaces"; the answer\'s "replaced" count goes to opts.onReplaced, only when the write was taken', async () => {
  const counts = []
  await withServer((req, res) => json(res, 200, { status: 'ok', replaced: 2 }), async (client, server) => {
    assert.equal(await client.rememberStatus('The user lives in Hangzhou now', { replaces: ['  The user lives in Beijing '], onReplaced: (n) => counts.push(n) }), 'saved')
    assert.deepEqual(server.requests[0].json.messages[0].replaces, ['The user lives in Beijing'], 'trimmed')
    assert.equal(server.requests[0].url, '/v1/remember')
    // Unusable quotes are dropped and the memory is still sent; at most three are kept.
    await client.rememberStatus('a', { replaces: [5, '', '   ', 'x'.repeat(501), 'one', 'one', 'two', 'three', 'four'] })
    assert.deepEqual(server.requests[1].json.messages[0].replaces, ['one', 'two', 'three'])
    for (const replaces of [undefined, null, [], [''], 'quote', 7, {}]) {
      await client.rememberStatus('b', { replaces })
      assert.ok(!('replaces' in server.requests.at(-1).json.messages[0]), JSON.stringify(replaces))
    }
  })
  assert.deepEqual(counts, [2])
  const seen = []
  const answers = [{ status: 'ok' }, { status: 'ok', replaced: 0 }, { status: 'ok', replaced: -1 }, { status: 'ok', replaced: 1.5 }, { status: 'ok', replaced: '1' }, { status: 'skipped', replaced: 1 }]
  let n = 0
  await withServer((req, res) => json(res, 200, answers[n++]), async (client) => {
    for (let i = 0; i < answers.length; i += 1) await client.rememberStatus('x', { replaces: ['q'], onReplaced: (c) => seen.push(c) })
  })
  assert.deepEqual(seen, [0], 'no count, a bad count, or a write that was not stored: no call; a real 0 is a count')
  const failed = []
  await withServer((req, res) => json(res, 503, { error: 'busy', code: 'busy' }), async (client) => {
    assert.notEqual(await client.rememberStatus('x', { replaces: ['q'], onReplaced: (c) => failed.push(c) }), 'saved')
  })
  assert.deepEqual(failed, [])
})

test('setReplaced: POST /v1/memories/replaced; by is the new memory or null for taking the mark off; the answer is the mark now stored', () =>
  withServer((req, res, entry) => json(res, 200, { status: 'ok', superseded_by: entry.json.by }), async (client, server) => {
    assert.deepEqual(await client.setReplaced({ speaker: 'dsh:local', source: 'memories', id: 'm-1', by: null }), { ok: true, by: null })
    const [req] = server.requests
    assert.equal(req.method, 'POST')
    assert.equal(req.url, '/v1/memories/replaced')
    assert.equal(req.headers.authorization, `Bearer ${TOKEN}`)
    assert.deepEqual(req.json, { speaker: 'dsh:local', source: 'memories', id: 'm-1', by: null })
    assert.deepEqual(await client.setReplaced({ speaker: 'dsh:local', source: 'memories', id: 'm-1', by: 'm-2' }), { ok: true, by: 'm-2' })
    assert.equal(server.requests[1].json.by, 'm-2')
  }))

test("setReplaced: the gateway's 404 unknown_memory is unknown, its 409 unsupported is cannot, 403, 404 and 405 of the route are unsupported, the rest failed; a bad request is not sent", async () => {
  const ask = (client) => client.setReplaced({ speaker: 'dsh:local', source: 'memories', id: 'm-1', by: null, timeoutMs: 1500 })
  const cases = [
    [404, 'unknown_memory', 'unknown'], [409, 'unsupported', 'cannot'],
    [403, 'forbidden', 'unsupported'], [404, 'not_found', 'unsupported'], [404, null, 'unsupported'], [405, 'method_not_allowed', 'unsupported'],
    [409, 'something_else', 'failed'], [400, 'bad_id', 'failed'], [401, 'unauthorized', 'failed'], [502, 'backend_unavailable', 'failed'], [503, 'busy', 'failed'],
  ]
  for (const [status, code, expected] of cases) {
    await withServer((req, res) => json(res, status, code === null ? 'not json' : { error: 'x', code }), async (client) => {
      assert.deepEqual(await ask(client), { ok: false, code: expected }, `${status} ${code}`)
    })
  }
  for (const body of [{}, { status: 'no', superseded_by: null }, { status: 'ok' }, { status: 'ok', superseded_by: 5 }, 'not json']) {
    await withServer((req, res) => json(res, 200, body), async (client) => {
      assert.deepEqual(await ask(client), { ok: false, code: 'failed' }, JSON.stringify(body))
    })
  }
  await withServer((req) => req.socket.destroy(), async (client) => {
    assert.deepEqual(await ask(client), { ok: false, code: 'failed' })
  })
  await withServer((req, res) => json(res, 200, { status: 'ok', superseded_by: null }), async (client, server) => {
    const good = { speaker: 'dsh:local', source: 'memories', id: 'm-1', by: null }
    const refused = [{ speaker: undefined }, { speaker: '' }, { source: '' }, { source: 5 }, { id: '' }, { id: 'i'.repeat(513) }, { by: '' }, { by: 5 }, { by: undefined }, { by: 'b'.repeat(513) }, { by: 'm-1' }]
    for (const extra of refused) assert.deepEqual(await client.setReplaced({ ...good, ...extra }), { ok: false, code: 'failed' }, JSON.stringify(extra))
    assert.equal(server.requests.length, 0)
  })
  assert.deepEqual(await createClient({}).setReplaced({ speaker: 'dsh:local', source: 'memories', id: 'm-1', by: null }), { ok: false, code: 'failed' })
})

test('listMemories and getMemory keep the field superseded_by of a replaced memory', async () => {
  const memory = { source: 'memories', id: 'm-1', text: 'Lives in Beijing', length: 16, fields: { kind: 'event', superseded_by: 'm-2' } }
  await withServer((req, res) => json(res, 200, req.url === '/v1/memories/get' ? { memory } : { memories: [memory], total: 1, offset: 0, stores: [STORE] }), async (client) => {
    assert.equal((await client.listMemories({ speaker: 'dsh:local' })).memories[0].fields.superseded_by, 'm-2')
    assert.equal((await client.getMemory({ speaker: 'dsh:local', source: 'memories', id: 'm-1' })).memory.fields.superseded_by, 'm-2')
  })
})

// ------------------------------------------------------------------ mood (the plugin's advanced.toolMoods)

test('MOODS: the six words of the gateway, in its order', () => {
  assert.deepEqual(MOODS, ['sad', 'angry', 'anxious', 'tired', 'lonely', 'happy'])
})

test('remember: a mood goes through when it is one of the six, and the message is refused for any other; null and undefined count as absent', () =>
  withServer(usual, async (client, server) => {
    for (const mood of MOODS) assert.equal(await client.rememberMessages([{ role: 'user', content: 'x', mood }]), 'saved', mood)
    assert.deepEqual(server.requests[3].json, { messages: [{ role: 'user', content: 'x', mood: 'tired' }] })
    assert.equal(await client.rememberMessages([{ role: 'user', content: 'x', mood: null }, { role: 'user', content: 'y', mood: undefined }]), 'saved')
    assert.deepEqual(server.requests[6].json, { messages: [{ role: 'user', content: 'x' }, { role: 'user', content: 'y' }] })
    const before = server.requests.length
    for (const mood of ['Sad', 'bored', '', false, 5, ['sad']]) assert.equal(await client.rememberMessages([{ role: 'user', content: 'x', mood }]), 'failed', JSON.stringify(mood))
    assert.equal(server.requests.length, before, 'nothing leaves the machine')
  }))

test('rememberStatus: the mood option goes into its one message as mood, after kind and event_date; one that is not a string is absent, a wrong word fails the call', () =>
  withServer(usual, async (client, server) => {
    assert.equal(await client.rememberStatus('a fact', { kind: 'plan', eventDate: '2026-12-01', mood: 'lonely' }), 'saved')
    assert.equal(server.requests[0].raw.toString('utf8'), '{"messages":[{"role":"user","content":"a fact","event_date":"2026-12-01","kind":"plan","mood":"lonely"}]}')
    await client.rememberStatus('a fact', { mood: 5 })
    assert.equal(server.requests[1].raw.toString('utf8'), '{"messages":[{"role":"user","content":"a fact"}]}')
    assert.equal(await client.rememberStatus('a fact', { mood: 'bored' }), 'failed')
    assert.equal(server.requests.length, 2)
  }))

test('a row keeps the field mood when it is a string, in the explain answer and in the memories list and read', () =>
  withServer((req, res) => json(res, 200, req.url === '/v1/memories/get'
    ? { memory: { source: 'memories', id: 'm-1', text: 'a', length: 1, fields: { kind: 'plan', mood: 'sad', junk: 'x' } } }
    : req.url === '/v1/memories/list'
      ? { memories: [{ source: 'memories', id: 'm-1', text: 'a', length: 1, fields: { mood: 'tired' } }], total: 1, offset: 0, stores: [STORE] }
      : { candidates: [{ ...GOOD, fields: { kind: 'event', mood: 'happy' } }, { ...GOOD, id: 'b', fields: { mood: 5 } }] }), async (client) => {
    const { candidates } = await client.explainRecall('hello there')
    assert.deepEqual(candidates.map((c) => c.fields), [{ kind: 'event', mood: 'happy' }, undefined])
    assert.deepEqual((await client.listMemories({ speaker: 'dsh:local' })).memories[0].fields, { mood: 'tired' })
    assert.deepEqual((await client.getMemory({ speaker: 'dsh:local', source: 'memories', id: 'm-1' })).memory.fields, { kind: 'plan', mood: 'sad' })
  }))
