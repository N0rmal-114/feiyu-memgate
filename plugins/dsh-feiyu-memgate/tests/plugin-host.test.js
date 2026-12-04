// The plugin with the optional host services: the /memgate command module, settings writes through
// the Settings service, the owner-only status route, the embedding add-on's service (appearing,
// changing in place, going away) and the copy into a new vector store. Fakes only: no gateway process.
import test from 'node:test'
import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { createGatewayManager } from '../src/gateway.js'
import { ART_FILES, ART_PATH, CHANGELOG_PATH, CORE_PATH, MEMORIES_PATH, MODELS_PATH, ROW_ID, STATUS_PATH, TRY_PATH, applyPlugin } from '../src/plugin.js'
import { migrationStateFile } from '../src/migrate.js'
import { EMBED_SERVICE, EMBEDDINGS_KEY_ENV, keywordIndexFile } from '../src/tiers.js'
import { OWNER, callRoute, createFakeHost, fakeClients, fakeConnection, fakeManagers, preStepPayload, tick, volatile } from './helpers/fake-host.js'

const PYTHON = Object.freeze({ executable: 'python-for-tests', argv: ['python-for-tests'], version: '3.12.4', source: 'path' })
const ADDON_KEY = 'fake-addon-key-0123'

const addon = (overrides = {}) => ({
  version: 1,
  state: 'ready',
  url: 'http://127.0.0.1:43123/v1',
  key: ADDON_KEY,
  model: 'bge-small-zh-v1.5',
  dimensions: 512,
  calibration: { preset: 'bge-small-zh', parity: 'exact', floor: 0.4, ceil: 0.8, query_prefix: '', document_prefix: '' },
  fingerprint: 'bge-small-zh-v1.5|f16|0123456789ab',
  models: [],
  ...overrides,
})

// Every group volatile, as the host hands them over; `values` overrides the starting values.
function volatileConfig(values = {}) {
  const groups = ['modules', 'retrieval', 'gateway', 'external', 'advanced']
  return Object.fromEntries(groups.map((g) => [g, volatile({ ...(g === 'advanced' ? { language: 'en' } : {}), ...values[g] })]))
}

// A Settings service that behaves like the host's: the change lands in the config, then the plugin
// hears loader/volatile-update.
function settingsApplier(host, config) {
  return (ns, ops) => {
    for (const op of ops) {
      const [group, key] = op.path
      const next = { ...config[group].get() }
      if (op.op === 'set') next[key] = op.value
      else delete next[key]
      config[group].set(next)
    }
    host.emit('loader/volatile-update', ops.map((op) => op.path))
  }
}

function setup({ values, services = [], deps = {}, entryId } = {}) {
  const host = createFakeHost(entryId ? { entryId } : {})
  const config = volatileConfig(values)
  if (services.includes('commands')) host.useCommands()
  if (services.includes('webServer')) host.useWebServer()
  if (services.includes('settings')) host.useSettings(settingsApplier(host, config))
  const managers = fakeManagers({ python: PYTHON })
  const plugin = applyPlugin(host.ctx, config, {
    createClient: fakeClients().createClient,
    createGatewayManager: managers.createGatewayManager,
    importHost: false,
    findPython: async () => PYTHON,
    countMemories: async () => 12,
    embedPollMs: 0,
    ...deps,
  })
  return { host, config, managers, plugin }
}

const run = (host, rawInput) => host.commands.get('memgate').handler({ rawInput, attachments: [], signal: new AbortController().signal })

// ------------------------------------------------------------------ commands

test('the command exists exactly while the host has a command registry and the switch is on', async () => {
  const { host, config } = setup({ services: ['commands'] })
  assert.ok(host.commands.has('memgate'))
  config.modules.set({ commands: false })
  host.emit('loader/volatile-update', [['modules']])
  assert.equal(host.commands.has('memgate'), false)
  config.modules.set({ commands: true })
  host.emit('loader/volatile-update', [['modules']])
  assert.ok(host.commands.has('memgate'))
  host.unprovide('commands')
  assert.equal(host.commands.has('memgate'), false, 'gone with the registry')
  host.useCommands()
  assert.ok(host.commands.has('memgate'), 'back with the registry')
  await host.unload()
  assert.equal(host.commands.size, 0)
})

test('/memgate set persists through the Settings service of this entry and applies live', async () => {
  const { host, config, managers, plugin } = setup({ services: ['commands', 'settings'], entryId: 'memory-row' })
  await plugin.settled()
  assert.equal(managers.created.length, 1)
  const reply = await run(host, 'set advanced.dailyWrites 10')
  assert.equal(reply.kind, 'success')
  assert.deepEqual(host.mutations, [{ ns: 'memory-row', ops: [{ op: 'set', path: ['advanced', 'dailyWrites'], value: 10 }] }])
  assert.equal(config.advanced.get().dailyWrites, 10)
  await plugin.settled()
  assert.equal(managers.created.length, 2, 'the gateway restarted with the new rule')
  assert.equal(managers.created[1].options.settings.advanced.dailyWrites, 10)
  assert.equal((await run(host, 'off searchTool')).kind, 'success')
  assert.equal(host.tools.has('memgate_search'), false)
  assert.equal((await run(host, 'reset searchTool')).kind, 'success')
  assert.equal(host.tools.has('memgate_search'), true)
})

test('switching advanced.linkedRecall restarts the managed gateway, and the same value does not', async () => {
  const { host, config, managers, plugin } = setup({ services: ['commands', 'settings'], entryId: 'memory-row' })
  await plugin.settled()
  assert.equal(managers.created.length, 1)
  assert.equal(managers.created[0].options.settings.advanced.linkedRecall, true)
  config.advanced.set({ ...config.advanced.get(), linkedRecall: false })
  host.emit('loader/volatile-update', [['advanced', 'linkedRecall']])
  await plugin.settled()
  assert.equal(managers.created.length, 2)
  assert.equal(managers.created[0].stopped, 1)
  assert.equal(managers.created[1].options.settings.advanced.linkedRecall, false)
  host.emit('loader/volatile-update', [['advanced', 'linkedRecall']])
  await plugin.settled()
  assert.equal(managers.created.length, 2, 'the same value does nothing')
  const reply = await run(host, 'set advanced.linkedRecall on')
  assert.equal(reply.kind, 'success')
  assert.deepEqual(host.mutations, [{ ns: 'memory-row', ops: [{ op: 'set', path: ['advanced', 'linkedRecall'], value: true }] }])
  await plugin.settled()
  assert.equal(managers.created.length, 3, 'set through the command restarts it too')
  assert.equal(managers.created[2].options.settings.advanced.linkedRecall, true)
})

test('switching advanced.dateRecall restarts the managed gateway, and the same value does not', async () => {
  const { host, config, managers, plugin } = setup({ services: ['commands', 'settings'], entryId: 'memory-row' })
  await plugin.settled()
  assert.equal(managers.created.length, 1)
  assert.equal(managers.created[0].options.settings.advanced.dateRecall, true)
  config.advanced.set({ ...config.advanced.get(), dateRecall: false })
  host.emit('loader/volatile-update', [['advanced', 'dateRecall']])
  await plugin.settled()
  assert.equal(managers.created.length, 2)
  assert.equal(managers.created[0].stopped, 1)
  assert.equal(managers.created[1].options.settings.advanced.dateRecall, false)
  host.emit('loader/volatile-update', [['advanced', 'dateRecall']])
  await plugin.settled()
  assert.equal(managers.created.length, 2, 'the same value does nothing')
  const reply = await run(host, 'set advanced.dateRecall on')
  assert.equal(reply.kind, 'success')
  await plugin.settled()
  assert.equal(managers.created.length, 3, 'set through the command restarts it too')
  assert.equal(managers.created[2].options.settings.advanced.dateRecall, true)
})

test('switching advanced.excerpts restarts the managed gateway with the budget stage changed, and the same value does not', async () => {
  const { host, config, managers, plugin } = setup({ services: ['commands', 'settings'], entryId: 'memory-row' })
  await plugin.settled()
  assert.equal(managers.created.length, 1)
  assert.equal(managers.created[0].options.settings.advanced.excerpts, true)
  config.advanced.set({ ...config.advanced.get(), excerpts: false })
  host.emit('loader/volatile-update', [['advanced', 'excerpts']])
  await plugin.settled()
  assert.equal(managers.created.length, 2)
  assert.equal(managers.created[0].stopped, 1)
  assert.equal(managers.created[1].options.settings.advanced.excerpts, false)
  host.emit('loader/volatile-update', [['advanced', 'excerpts']])
  await plugin.settled()
  assert.equal(managers.created.length, 2, 'the same value does nothing')
  const reply = await run(host, 'set advanced.excerpts on')
  assert.equal(reply.kind, 'success')
  assert.deepEqual(host.mutations, [{ ns: 'memory-row', ops: [{ op: 'set', path: ['advanced', 'excerpts'], value: true }] }])
  await plugin.settled()
  assert.equal(managers.created.length, 3, 'set through the command restarts it too')
  assert.equal(managers.created[2].options.settings.advanced.excerpts, true)
})

test('the entry id falls back to the row id, and a host without Settings is told plainly', async () => {
  const host = createFakeHost()
  host.ctx.fiber = undefined
  host.useCommands()
  host.useSettings()
  applyPlugin(host.ctx, volatileConfig(), { createClient: fakeClients().createClient, createGatewayManager: fakeManagers().createGatewayManager, importHost: false, embedPollMs: 0 })
  await run(host, 'off autoCapture')
  assert.match((await run(host, 'on autoCapture')).text, /^Saved/)
  assert.equal(host.mutations[0].ns, ROW_ID)
  const bare = setup({ services: ['commands'] })
  const reply = await run(bare.host, 'use keyword')
  assert.equal(reply.kind, 'error')
  assert.match(reply.text, /no Settings service/)
})

// ------------------------------------------------------------------ status

test('the status route: owner only, GET and HEAD, no secret, removed on unload', async () => {
  const { host, plugin } = setup({ services: ['webServer'], values: { external: { token: 'fake-external-token' }, retrieval: { apiKey: 'fake-endpoint-key' } } })
  await plugin.settled()
  const route = host.routes.get(STATUS_PATH)
  assert.ok(route, 'registered while the host has a web server')
  assert.equal(route.kind, 'exact')
  assert.equal(route.auth, 'required')
  assert.equal((await callRoute(route, { peer: undefined })).status, 503, 'no Peer and no connection service: nobody to vouch')
  assert.equal((await callRoute(route, { peer: { principal: { kind: 'guest' } } })).status, 403)
  const post = await callRoute(route, { method: 'POST', peer: OWNER })
  assert.equal(post.status, 405)
  assert.equal(post.headers.allow, 'GET, HEAD')
  const head = await callRoute(route, { method: 'HEAD', peer: OWNER })
  assert.equal(head.status, 200)
  assert.equal(head.body, '')
  const ok = await callRoute(route, { peer: OWNER })
  assert.equal(ok.status, 200)
  assert.equal(ok.headers['cache-control'], 'no-store')
  const body = JSON.parse(ok.body)
  assert.equal(body.gateway.mode, 'managed')
  assert.equal(body.gateway.state, 'running')
  assert.deepEqual(body.python, { found: true, version: '3.12.4', source: 'path', executable: 'python-for-tests' })
  assert.deepEqual(body.runtime, { platform: process.platform, arch: process.arch, node: process.versions.node }, 'what the plugin runs on, for a feedback report')
  assert.deepEqual(body.store, { tier: 'keyword', id: 'keyword', type: 'sqlite', file: 'memories.db', count: 12, hybrid: false })
  assert.deepEqual(body.retrieval.hybrid, { setting: false, active: false })
  assert.deepEqual(body.secrets, { 'external.token': true, 'retrieval.apiKey': true })
  assert.equal(body.retrieval.setting, 'auto')
  assert.equal(body.retrieval.active, 'keyword')
  assert.deepEqual(body.retrieval.tiers.map((t) => [t.name, t.available]), [['keyword', true], ['endpoint', false], ['local', false]])
  for (const secret of ['fake-external-token', 'fake-endpoint-key']) assert.ok(!ok.body.includes(secret))
  await host.unload()
  assert.equal(host.routes.size, 0)
})

const PACKAGE_VERSION = JSON.parse(fs.readFileSync(new URL('../package.json', import.meta.url), 'utf8')).version

test('the changelog route: owner only, GET and HEAD, the released entries of the package file, removed on unload', async () => {
  const { host, plugin } = setup({ services: ['webServer'] })
  await plugin.settled()
  const route = host.routes.get(CHANGELOG_PATH)
  assert.ok(route, 'registered next to the status route')
  assert.equal(CHANGELOG_PATH, '/feiyu-memgate/changelog')
  assert.deepEqual([route.kind, route.auth], ['exact', 'required'])
  assert.equal((await callRoute(route, { peer: undefined })).status, 503)
  assert.equal((await callRoute(route, { peer: { principal: { kind: 'guest' } } })).status, 403)
  const post = await callRoute(route, { method: 'POST', peer: OWNER })
  assert.equal(post.status, 405)
  assert.equal(post.headers.allow, 'GET, HEAD')
  const head = await callRoute(route, { method: 'HEAD', peer: OWNER })
  assert.equal(head.status, 200)
  assert.equal(head.body, '')
  const ok = await callRoute(route, { peer: OWNER })
  assert.equal(ok.status, 200)
  assert.equal(ok.headers['cache-control'], 'no-store')
  const body = JSON.parse(ok.body)
  assert.deepEqual(Object.keys(body), ['version', 'entries'])
  assert.equal(body.version, PACKAGE_VERSION)
  assert.ok(body.entries.length >= 1)
  assert.equal(body.entries[0].version, PACKAGE_VERSION, 'the newest released entry is this version')
  assert.deepEqual(Object.keys(body.entries[0]), ['version', 'title', 'body'])
  assert.ok(!body.entries.some((e) => e.version === null || e.title === '未发布'))
  await host.unload()
  assert.equal(host.routes.size, 0)
})

test('the art routes: one per drawing of client/art, owner only, GET and HEAD, WebP bytes with a tag that answers 304', async () => {
  const { host, plugin } = setup({ services: ['webServer'] })
  await plugin.settled()
  assert.equal(ART_PATH, '/feiyu-memgate/art/')
  assert.deepEqual([...ART_FILES].sort(), fs.readdirSync(new URL('../client/art/', import.meta.url)).sort(), 'every file of client/art has a route and the other way round')
  for (const name of ART_FILES) {
    const route = host.routes.get(ART_PATH + name)
    assert.ok(route, name)
    assert.deepEqual([route.kind, route.auth], ['exact', 'required'])
    assert.equal((await callRoute(route, { peer: undefined })).status, 503)
    assert.equal((await callRoute(route, { peer: { principal: { kind: 'guest' } } })).status, 403)
    const post = await callRoute(route, { method: 'POST', peer: OWNER })
    assert.equal(post.status, 405)
    assert.equal(post.headers.allow, 'GET, HEAD')
    const ok = await callRoute(route, { peer: OWNER, raw: true })
    assert.equal(ok.status, 200)
    assert.equal(ok.headers['content-type'], 'image/webp')
    assert.equal(ok.headers['x-content-type-options'], 'nosniff')
    assert.equal(ok.headers['cache-control'], 'private, no-cache')
    const bytes = fs.readFileSync(new URL('../client/art/' + name, import.meta.url))
    assert.ok(Buffer.isBuffer(ok.body) && ok.body.equals(bytes), 'the bytes of the file')
    assert.equal(ok.body.subarray(0, 4).toString('latin1'), 'RIFF')
    assert.equal(ok.body.subarray(8, 12).toString('latin1'), 'WEBP')
    assert.equal(ok.headers['content-length'], String(bytes.length))
    assert.match(ok.headers.etag, /^"[0-9a-f]{16}"$/)
    const head = await callRoute(route, { method: 'HEAD', peer: OWNER })
    assert.equal(head.status, 200)
    assert.equal(head.body, '')
    const again = await callRoute(route, { peer: OWNER, headers: { 'if-none-match': ok.headers.etag } })
    assert.equal(again.status, 304)
    assert.equal(again.body, '')
  }
  await host.unload()
  assert.equal(host.routes.size, 0)
})

test('the art routes: a missing, empty or oversized file answers 404 with no path; the name never comes from the request', async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'memgate-art-'))
  const { host, plugin } = setup({ services: ['webServer'], deps: { artDir: dir } })
  await plugin.settled()
  const [first, second, third] = ART_FILES
  fs.writeFileSync(path.join(dir, second), '')
  fs.writeFileSync(path.join(dir, third), Buffer.alloc(600 * 1024, 1))
  for (const name of [first, second, third]) {
    const answer = await callRoute(host.routes.get(ART_PATH + name), { peer: OWNER })
    assert.equal(answer.status, 404, name)
    assert.equal(answer.body, '')
  }
  // A request for another address is not this route's business: the route reads its own fixed name.
  fs.writeFileSync(path.join(dir, first), 'RIFF0000WEBPtest')
  const route = host.routes.get(ART_PATH + first)
  const odd = await callRoute(route, { peer: OWNER, url: ART_PATH + '../../package.json' })
  assert.equal(odd.status, 200)
  assert.equal(odd.body, 'RIFF0000WEBPtest')
  assert.equal(host.routes.get(ART_PATH + 'package.json'), undefined)
  await host.unload()
  fs.rmSync(dir, { recursive: true, force: true })
})

test('the changelog route: 0.2.2-rc.1 asks connection.admit() like the status route', async () => {
  const { host, plugin } = setup({ services: ['webServer'] })
  await plugin.settled()
  const route = host.routes.get(CHANGELOG_PATH)
  host.provide('connection', fakeConnection({ peer: OWNER }))
  assert.equal((await callRoute(route)).status, 200)
  host.provide('connection', fakeConnection({ rejection: 401 }))
  assert.equal((await callRoute(route)).status, 401)
  host.provide('connection', fakeConnection({ peer: { principal: { kind: 'guest' } } }))
  assert.equal((await callRoute(route)).status, 403)
  await host.unload()
})

test('the changelog route: a missing or unreadable file answers no entries, never an error or a path; a changed file is read again', async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'memgate-changelog-'))
  const file = path.join(dir, 'CHANGELOG.md')
  const { host, plugin } = setup({ services: ['webServer'], deps: { changelogFile: file } })
  await plugin.settled()
  const route = host.routes.get(CHANGELOG_PATH)
  const missing = await callRoute(route, { peer: OWNER })
  assert.equal(missing.status, 200)
  assert.deepEqual(JSON.parse(missing.body), { version: PACKAGE_VERSION, entries: [] })
  assert.ok(!missing.body.includes(dir))

  fs.writeFileSync(file, `## 99.0.0\n\nfuture\n\n## 未发布\n\nnot yet\n\n## ${PACKAGE_VERSION}\n\n日期：2026-11-18。\n\n- one\n\n## 0.0.1\n\nfirst\n`)
  const first = JSON.parse((await callRoute(route, { peer: OWNER })).body)
  assert.deepEqual(first.entries.map((e) => e.version), [PACKAGE_VERSION, '0.0.1'], 'a newer version and 未发布 are left out')
  fs.writeFileSync(file, `## ${PACKAGE_VERSION}\n\nchanged and longer\n`)
  const second = JSON.parse((await callRoute(route, { peer: OWNER })).body)
  assert.deepEqual(second.entries.map((e) => e.body), ['changed and longer'])

  fs.rmSync(file)
  fs.mkdirSync(file) // a folder where the file should be: reading fails
  assert.deepEqual(JSON.parse((await callRoute(route, { peer: OWNER })).body).entries, [])
  fs.rmSync(dir, { recursive: true, force: true })
})

test('0.2.2-rc.1: without a Peer the route asks connection.admit() and follows its answer', async () => {
  const { host, plugin } = setup({ services: ['webServer'] })
  await plugin.settled()
  const route = host.routes.get(STATUS_PATH)
  const answers = [[{ peer: OWNER }, 200], [{ rejection: 401 }, 401], [{ rejection: 403 }, 403], [{ peer: { principal: { kind: 'guest' } } }, 403]]
  for (const [answer, status] of answers) {
    const connection = fakeConnection(answer)
    host.provide('connection', connection)
    const response = await callRoute(route, { headers: { host: '127.0.0.1:1' } })
    assert.equal(response.status, status, JSON.stringify(answer))
    assert.equal(connection.seen.length, 1, 'the request itself is what the connection judges')
    assert.equal(connection.seen[0].headers.host, '127.0.0.1:1')
  }
  host.provide('connection', fakeConnection(() => { throw new Error('broken') }))
  assert.equal((await callRoute(route)).status, 503)
  // A Peer handed over by the web server (0.2.2-rc.3) wins; the connection is not asked again.
  const connection = fakeConnection({ rejection: 401 })
  host.provide('connection', connection)
  assert.equal((await callRoute(route, { peer: OWNER })).status, 200)
  assert.equal(connection.seen.length, 0)
  await host.unload()
})

test('the page routes come and go with the web server', async () => {
  const { host } = setup()
  assert.equal(host.routes.size, 0)
  host.useWebServer()
  const all = [CHANGELOG_PATH, CORE_PATH, MEMORIES_PATH, MODELS_PATH, STATUS_PATH, TRY_PATH, ...ART_FILES.map((name) => ART_PATH + name)]
  assert.deepEqual([...host.routes.keys()].sort(), all.sort())
  host.unprovide('webServer')
  host.useWebServer()
  assert.equal(host.routes.size, all.length, 'registered again, not twice')
})

// ------------------------------------------------------------------ the trial bench route

const EXTERNAL = { url: 'http://127.0.0.1:9', token: 'fake-token-for-tests-only' }
const EXPLAINED = { ok: true, stages: ['min_score'], candidates: [{ source: 'memories', id: 'm-1', found: 0.6, score: 0.6, outcome: 'delivered', stage: null, addedBy: null, text: 'Drinks oolong', date: '2026-11-01' }], more: 0, failed: 0, busy: 0, cut: false }

function trialSetup({ handlers, values } = {}) {
  const clients = fakeClients(handlers)
  const made = setup({
    services: ['webServer'],
    values: { gateway: { mode: 'external' }, external: EXTERNAL, ...values },
    deps: { createClient: clients.createClient },
  })
  return { ...made, clients, route: made.host.routes.get(TRY_PATH) }
}
const ask = (route, query, extra = {}) => callRoute(route, { method: 'POST', peer: OWNER, headers: { 'content-type': 'application/json' }, body: JSON.stringify({ query }), ...extra })

test('the trial route: owner only, POST only, JSON only, 8 KiB at most, never cached', async () => {
  const { route, clients } = trialSetup()
  assert.equal(route.kind, 'exact')
  assert.equal(route.auth, 'required')
  assert.equal(route.path, '/feiyu-memgate/try')
  const guest = await ask(route, 'What tea do I like in the morning?', { peer: { principal: { kind: 'guest' } } })
  assert.equal(guest.status, 403)
  assert.deepEqual(JSON.parse(guest.body), { code: 'forbidden', message: 'owner access required' })
  assert.equal((await ask(route, 'What tea do I like in the morning?', { peer: undefined })).status, 503)
  for (const method of ['GET', 'HEAD', 'PUT', 'DELETE']) {
    const refused = await callRoute(route, { method, peer: OWNER })
    assert.equal(refused.status, 405, method)
    assert.equal(refused.headers.allow, 'POST')
    assert.equal(refused.headers['cache-control'], 'no-store')
  }
  const wrongType = await callRoute(route, { method: 'POST', peer: OWNER, headers: { 'content-type': 'text/plain' }, body: '{}' })
  assert.deepEqual([wrongType.status, JSON.parse(wrongType.body).code], [415, 'unsupported-media-type'])
  const big = await callRoute(route, { method: 'POST', peer: OWNER, headers: { 'content-type': 'application/json' }, body: JSON.stringify({ query: 'a'.repeat(9000) }) })
  assert.deepEqual([big.status, JSON.parse(big.body).code], [413, 'too-large'])
  const broken = await callRoute(route, { method: 'POST', peer: OWNER, headers: { 'content-type': 'application/json' }, body: '{nope' })
  assert.deepEqual([broken.status, JSON.parse(broken.body).code], [400, 'bad-json'])
  assert.equal(clients.calls.explain.length, 0, 'no refusal reached the gateway')
  const ok = await ask(route, 'What tea do I like in the morning?')
  assert.equal(ok.headers['cache-control'], 'no-store')
  assert.equal(ok.headers['content-type'], 'application/json; charset=utf-8')
})

test('the trial route: a query that is not a string, is empty or is over 500 characters is a 400 bad-query', async () => {
  const { route, clients } = trialSetup()
  const bodies = [{}, { query: 5 }, { query: null }, { query: ['tea'] }, { query: '' }, { query: '  \n ' }, { query: 'a'.repeat(501) }, { query: '茶'.repeat(501) }, [], 'tea', null, 7]
  for (const body of bodies) {
    const response = await callRoute(route, { method: 'POST', peer: OWNER, headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) })
    assert.equal(response.status, 400, JSON.stringify(body))
    assert.deepEqual(JSON.parse(response.body), { code: 'bad-query' })
  }
  assert.equal(clients.calls.explain.length, 0)
  assert.equal((await ask(route, '茶'.repeat(500))).status, 200, '500 code points are fine')
  assert.equal((await ask(route, '😀'.repeat(20) + '喜欢喝茶')).status, 200, 'code points, not UTF-16 units')
})

test('the trial route: a sentence the plugin would make no recall for answers no-recall, without asking the gateway', async () => {
  const { route, clients } = trialSetup()
  for (const text of ['嗯', '/compact', 'ok']) {
    const response = await ask(route, text)
    assert.equal(response.status, 200, text)
    assert.deepEqual(JSON.parse(response.body), { ok: false, code: 'no-recall' }, text)
  }
  assert.equal(clients.calls.explain.length, 0)
})

test('the trial route: no gateway answers unavailable; unsupported and failed pass through; an exception is failed and logs only its kind', async () => {
  const none = setup({ services: ['webServer'], values: { gateway: { mode: 'external' }, external: { url: '', token: '' } }, deps: { createClient: fakeClients().createClient } })
  assert.deepEqual(JSON.parse((await ask(none.host.routes.get(TRY_PATH), 'What tea do I like in the morning?')).body), { ok: false, code: 'unavailable' })

  const unsupported = trialSetup({ handlers: { explain: async () => ({ ok: false, code: 'unsupported' }) } })
  assert.deepEqual(JSON.parse((await ask(unsupported.route, 'What tea do I like in the morning?')).body), { ok: false, code: 'unsupported' })
  const failed = trialSetup({ handlers: { explain: async () => ({ ok: false, code: 'failed' }) } })
  assert.deepEqual(JSON.parse((await ask(failed.route, 'What tea do I like in the morning?')).body), { ok: false, code: 'failed' })

  const secret = 'What secret tea do I like in the morning?'
  const broken = trialSetup({ handlers: { explain: async () => { throw new TypeError(`broke on ${secret}`) } } })
  const response = await ask(broken.route, secret)
  assert.equal(response.status, 200)
  assert.deepEqual(JSON.parse(response.body), { ok: false, code: 'failed' })
  const warned = broken.host.logs.filter((l) => l.level === 'warn').map((l) => l.text)
  assert.equal(warned.length, 1)
  assert.match(warned[0], /trial/)
  assert.ok(!warned[0].includes('secret'), warned[0])
})

test('the trial route: a good answer passes through with the limit, the built query, the trial label and nothing logged', async () => {
  const { route, clients, host } = trialSetup({ handlers: { explain: async () => EXPLAINED }, values: { advanced: { language: 'en', recallLimit: 3 } } })
  const response = await ask(route, 'What tea do I like in the morning?')
  assert.equal(response.status, 200)
  assert.deepEqual(JSON.parse(response.body), { ...EXPLAINED, limit: 3 })
  assert.equal(clients.calls.explain.length, 1)
  assert.equal(clients.calls.explain[0].query, 'What tea do I like in the morning?')
  assert.equal(clients.calls.explain[0].limit, 3, 'the client made for the recall limit setting')
  assert.deepEqual(clients.calls.explain[0].opts, { context: { channel: 'dsh', via: 'trial' }, speaker: 'dsh:local' }, 'the label and the account')
  assert.equal(host.logs.length, 0, 'nothing about the query or the result is logged')
})

test('the trial route: a turn after a trial behaves as if the trial had not happened', async () => {
  const found = { results: [{ text: 'Drinks oolong every morning', source: 'memories', id: 'm1', score: 0.9 }], more: 0, failed: 0, busy: 0 }
  const turns = []
  for (const withTrial of [false, true]) {
    const { host, clients, route, plugin } = trialSetup({ handlers: { recall: async () => found, explain: async () => EXPLAINED } })
    await plugin.settled()
    const before = JSON.stringify(await (await callRoute(host.routes.get(STATUS_PATH), { peer: OWNER })).body)
    if (withTrial) {
      for (let i = 0; i < 3; i += 1) await ask(route, 'What tea do I like in the morning?')
      assert.equal(JSON.stringify(await (await callRoute(host.routes.get(STATUS_PATH), { peer: OWNER })).body), before, 'the status counters did not move')
    }
    const decision = await host.preStep(preStepPayload())
    turns.push({ recalls: clients.calls.recall.map((c) => c.query), block: decision.messages.map((m) => m.content?.map?.((b) => b.text).join('')), explain: clients.calls.explain.length })
  }
  assert.equal(turns[1].explain, 3)
  assert.deepEqual({ ...turns[1], explain: 0 }, { ...turns[0], explain: 0 })
  assert.equal(turns[1].recalls.length, 1)
  assert.ok(turns[1].block.some((t) => t?.includes('Drinks oolong every morning')), 'the memory is still given: a trial did not mark it as already given')
})

// ------------------------------------------------------------------ the core memory routes

const CORE_ITEM = { id: 'm-1', source: 'memories', text: 'Drinks oolong in the morning', date: '2026-11-01', how: 'rule' }
const CORE_ADDED = { id: 'm-2', source: 'memories', text: 'Has a black cat called Coal', how: 'added' }
const CORE_DETAIL = {
  ok: true,
  day: '2026-11-28',
  core: [CORE_ITEM, CORE_ADDED],
  leftOut: [{ id: 'm-3', source: 'memories', text: 'Moved to Hangzhou last month', date: '2026-10-20' }],
  removed: [{ id: 'm-4', source: 'memories', text: 'Likes green tea after lunch' }, { id: 'm-5', source: 'memories' }],
  characters: 49,
  budget: 800,
  rule: 'identity',
}

function coreSetup({ handlers, values } = {}) {
  const clients = fakeClients(handlers)
  const made = setup({
    services: ['webServer'],
    values: { gateway: { mode: 'external' }, external: EXTERNAL, modules: { autoRecall: true }, advanced: { language: 'en', coreMemory: true }, ...values },
    deps: { createClient: clients.createClient },
  })
  return { ...made, clients, route: made.host.routes.get(CORE_PATH) }
}
const getCore = (route, extra = {}) => callRoute(route, { peer: OWNER, ...extra })
const markCore = (route, body, extra = {}) => callRoute(route, { method: 'POST', peer: OWNER, headers: { 'content-type': 'application/json' }, body: JSON.stringify(body), ...extra })
const plainStands = (clients) => clients.calls.standing.filter((call) => call.opts.detail !== true).length

test('the core route: owner only, GET and HEAD read, POST marks, nothing else, never cached', async () => {
  const { route, clients } = coreSetup({ handlers: { standing: async () => CORE_DETAIL } })
  assert.equal(route.kind, 'exact')
  assert.equal(route.auth, 'required')
  assert.equal(route.path, '/feiyu-memgate/core')
  const guest = await getCore(route, { peer: { principal: { kind: 'guest' } } })
  assert.equal(guest.status, 403)
  assert.deepEqual(JSON.parse(guest.body), { code: 'forbidden', message: 'owner access required' })
  assert.equal((await getCore(route, { peer: undefined })).status, 503)
  assert.equal((await markCore(route, { source: 'memories', id: 'm-1', mark: 'none' }, { peer: { principal: { kind: 'guest' } } })).status, 403)
  for (const method of ['PUT', 'DELETE', 'PATCH']) {
    const refused = await callRoute(route, { method, peer: OWNER })
    assert.equal(refused.status, 405, method)
    assert.equal(refused.headers.allow, 'GET, HEAD, POST')
  }
  assert.equal(clients.calls.standing.length + clients.calls.markCore.length, 0, 'no refusal reached the gateway')
  const head = await callRoute(route, { method: 'HEAD', peer: OWNER })
  assert.equal(head.status, 200)
  assert.equal(head.body, '')
  const ok = await getCore(route)
  assert.equal(ok.headers['cache-control'], 'no-store')
  assert.equal(ok.headers['content-type'], 'application/json; charset=utf-8')
})

test('the core route: GET asks the gateway for the management view and passes the answer on, without marking anything', async () => {
  const { route, clients, host } = coreSetup({ handlers: { standing: async () => CORE_DETAIL } })
  const answer = await getCore(route)
  assert.equal(answer.status, 200)
  assert.deepEqual(JSON.parse(answer.body), CORE_DETAIL)
  assert.equal(clients.calls.standing.length, 1)
  assert.deepEqual(clients.calls.standing[0].opts, { speaker: 'dsh:local', detail: true, context: { channel: 'dsh', via: 'core' } })
  assert.equal(clients.calls.markCore.length, 0, 'reading marks nothing')
  assert.equal(host.logs.length, 0, 'nothing about the memories is logged')
})

test('the core route: missing lists read as empty and missing numbers as 0', async () => {
  const { route } = coreSetup({ handlers: { standing: async () => ({ ok: true, day: '2026-11-28', core: [] }) } })
  assert.deepEqual(JSON.parse((await getCore(route)).body), { ok: true, day: '2026-11-28', core: [], leftOut: [], removed: [], characters: 0, budget: 0, rule: 'none' })
})

test('the core route: the rule is passed on, and reads as none when the gateway did not say (or said something else)', async () => {
  for (const [given, expected] of [['none', 'none'], ['identity', 'identity'], [undefined, 'none'], ['other', 'none']]) {
    const { route } = coreSetup({ handlers: { standing: async () => ({ ok: true, day: '2026-11-28', core: [], ...(given === undefined ? {} : { rule: given }) }) } })
    assert.equal(JSON.parse((await getCore(route)).body).rule, expected, String(given))
  }
})

test('the core route: off while the setting or automatic recall is off, and the gateway is not called', async () => {
  for (const values of [{ advanced: { language: 'en', coreMemory: false } }, { modules: { autoRecall: false } }, { modules: { autoRecall: false }, advanced: { language: 'en', coreMemory: false } }]) {
    const { route, clients } = coreSetup({ values })
    assert.deepEqual(JSON.parse((await getCore(route)).body), { ok: false, code: 'off' }, JSON.stringify(values))
    assert.deepEqual(JSON.parse((await markCore(route, { source: 'memories', id: 'm-1', mark: 'add' })).body), { ok: false, code: 'off' })
    assert.equal(clients.calls.standing.length + clients.calls.markCore.length, 0)
  }
})

test('the core route: no gateway is unavailable; unsupported and failed pass through; an exception is failed and logs only its kind', async () => {
  const none = coreSetup({ values: { external: { url: '', token: '' } } })
  assert.deepEqual(JSON.parse((await getCore(none.route)).body), { ok: false, code: 'unavailable' })
  assert.deepEqual(JSON.parse((await markCore(none.route, { source: 'memories', id: 'm-1', mark: 'add' })).body), { ok: false, code: 'unavailable' })
  for (const code of ['unsupported', 'failed']) {
    const one = coreSetup({ handlers: { standing: async () => ({ ok: false, code }) } })
    assert.deepEqual(JSON.parse((await getCore(one.route)).body), { ok: false, code })
  }
  const odd = coreSetup({ handlers: { standing: async () => ({ ok: false, code: 'something-new' }) } })
  assert.deepEqual(JSON.parse((await getCore(odd.route)).body), { ok: false, code: 'failed' })
  const secret = 'Has a secret black cat'
  const broken = coreSetup({ handlers: { standing: async () => { throw new TypeError(`broke on ${secret}`) }, markCore: async () => { throw new TypeError(`broke on ${secret}`) } } })
  for (const response of [await getCore(broken.route), await markCore(broken.route, { source: 'memories', id: 'm-1', mark: 'add' })]) {
    assert.equal(response.status, 200)
    assert.deepEqual(JSON.parse(response.body), { ok: false, code: 'failed' })
  }
  const warned = broken.host.logs.filter((l) => l.level === 'warn').map((l) => l.text)
  assert.equal(warned.length, 2)
  for (const text of warned) assert.ok(/core/.test(text) && !text.includes('secret'), text)
})

test('the core route: POST sends one mark with the account and answers how many changed', async () => {
  const { route, clients, host } = coreSetup({ handlers: { markCore: async () => ({ ok: true, changed: 1 }) } })
  for (const mark of ['add', 'remove', 'none']) {
    const answer = await markCore(route, { source: 'memories', id: 'm-1', mark })
    assert.equal(answer.status, 200)
    assert.equal(answer.headers['cache-control'], 'no-store')
    assert.deepEqual(JSON.parse(answer.body), { ok: true, changed: 1 })
  }
  assert.deepEqual(clients.calls.markCore.map((call) => call.entries), ['add', 'remove', 'none'].map((mark) => [{ source: 'memories', id: 'm-1', mark }]))
  assert.deepEqual(clients.calls.markCore[0].opts, { speaker: 'dsh:local' })
  assert.equal(clients.calls.standing.length, 0, 'a mark does not read the list')
  assert.equal(host.logs.length, 0)
})

test('the core route: POST passes unsupported, unknown and failed on', async () => {
  for (const code of ['unsupported', 'unknown', 'failed']) {
    const { route } = coreSetup({ handlers: { markCore: async () => ({ ok: false, code }) } })
    assert.deepEqual(JSON.parse((await markCore(route, { source: 'memories', id: 'm-1', mark: 'add' })).body), { ok: false, code })
  }
  const odd = coreSetup({ handlers: { markCore: async () => ({ ok: false, code: 'something-new' }) } })
  assert.deepEqual(JSON.parse((await markCore(odd.route, { source: 'memories', id: 'm-1', mark: 'add' })).body), { ok: false, code: 'failed' })
})

test('the core route: POST refuses a body that is not { source, id, mark } with the limits of the client, 8 KiB and JSON only', async () => {
  const { route, clients } = coreSetup()
  const bodies = [
    {}, [], 'add', null, 7,
    { source: 'memories', id: 'm-1' },
    { source: 'memories', id: 'm-1', mark: 'delete' },
    { source: 'memories', id: 'm-1', mark: 7 },
    { source: 'memories', id: 'm-1', mark: 'ADD' },
    { source: '', id: 'm-1', mark: 'add' },
    { source: 'memories', id: '', mark: 'add' },
    { source: 5, id: 'm-1', mark: 'add' },
    { source: 'memories', id: ['m-1'], mark: 'add' },
    { source: 's'.repeat(129), id: 'm-1', mark: 'add' },
    { source: 'memories', id: 'i'.repeat(513), mark: 'add' },
  ]
  for (const body of bodies) {
    const response = await markCore(route, body)
    assert.equal(response.status, 400, JSON.stringify(body))
    assert.deepEqual(JSON.parse(response.body), { code: 'bad-mark' })
  }
  assert.equal(clients.calls.markCore.length, 0)
  assert.equal((await markCore(route, { source: 's'.repeat(128), id: 'i'.repeat(512), mark: 'add' })).status, 200, 'the limits themselves are fine')
  assert.equal((await markCore(route, { source: '茶'.repeat(128), id: '茶'.repeat(512), mark: 'add' })).status, 200, 'code points, not UTF-16 units')
  const wrongType = await callRoute(route, { method: 'POST', peer: OWNER, headers: { 'content-type': 'text/plain' }, body: '{}' })
  assert.deepEqual([wrongType.status, JSON.parse(wrongType.body).code], [415, 'unsupported-media-type'])
  const big = await callRoute(route, { method: 'POST', peer: OWNER, headers: { 'content-type': 'application/json' }, body: JSON.stringify({ source: 'memories', id: 'a'.repeat(9000), mark: 'add' }) })
  assert.deepEqual([big.status, JSON.parse(big.body).code], [413, 'too-large'])
  const broken = await callRoute(route, { method: 'POST', peer: OWNER, headers: { 'content-type': 'application/json' }, body: '{nope' })
  assert.deepEqual([broken.status, JSON.parse(broken.body).code], [400, 'bad-json'])
  assert.equal(clients.calls.markCore.length, 2, 'only the two good bodies reached the gateway')
})

test('the core route: the plugin forgets the core it holds after an ok mark or an ok read, and keeps it after a failed mark', async () => {
  let ok = true
  const { host, route, clients } = coreSetup({ handlers: { markCore: async () => (ok ? { ok: true, changed: 1 } : { ok: false, code: 'unknown' }) } })
  const turn = () => host.preStep(preStepPayload())
  await turn()
  await turn()
  assert.equal(plainStands(clients), 1, 'two conversations, one request: the cache holds the core')
  ok = false
  await markCore(route, { source: 'memories', id: 'm-1', mark: 'add' })
  await turn()
  assert.equal(plainStands(clients), 1, 'a refused mark changed nothing, so the cache stays')
  ok = true
  await markCore(route, { source: 'memories', id: 'm-1', mark: 'add' })
  await turn()
  assert.equal(plainStands(clients), 2, 'after an ok mark the next turn asks again')
  await getCore(route)
  await turn()
  assert.equal(plainStands(clients), 3, 'the management view makes the gateway choose again, so the next turn asks afresh')
})

test('the core route: the status route stays free of memory text, whatever the core route has read', async () => {
  const { host, route, plugin } = coreSetup({ handlers: { standing: async () => CORE_DETAIL } })
  await plugin.settled()
  await getCore(route)
  const status = await callRoute(host.routes.get(STATUS_PATH), { peer: OWNER })
  for (const text of [CORE_ITEM.text, CORE_ADDED.text, CORE_DETAIL.leftOut[0].text, CORE_ITEM.id, 'dsh:local']) assert.ok(!status.body.includes(text), text)
})

// ------------------------------------------------------------------ the memories route (the Memories tab)

const LISTING = {
  ok: true,
  memories: [{ source: 'memories', id: 'm-1', text: 'Drinks oolong in the morning', length: 28, cut: false, date: '2026-11-01', cues: ['tea'] }],
  total: 1, offset: 0,
  stores: [{ source: 'memories', count: 1, listable: true, cues: true }],
}
const WHOLE_MEMORY = { source: 'memories', id: 'm-1', text: 'Drinks oolong in the morning', length: 28, date: '2026-11-01', fields: { kind: 'event' }, cues: ['tea'] }

function memoriesSetup({ handlers, values } = {}) {
  const clients = fakeClients(handlers)
  const made = setup({
    services: ['webServer'],
    values: { gateway: { mode: 'external' }, external: EXTERNAL, ...values },
    deps: { createClient: clients.createClient },
  })
  return { ...made, clients, route: made.host.routes.get(MEMORIES_PATH) }
}
const memories = (route, body, extra = {}) => callRoute(route, { method: 'POST', peer: OWNER, headers: { 'content-type': 'application/json' }, body: JSON.stringify(body), ...extra })
const answerOf = (response) => JSON.parse(response.body)
const memoryCalls = (clients) => clients.calls.listMemories.length + clients.calls.getMemory.length + clients.calls.setCues.length + clients.calls.setReplaced.length

test('the memories route: a POST route owner only, nothing else is allowed, never cached', async () => {
  const { route, clients } = memoriesSetup()
  assert.equal(MEMORIES_PATH, '/feiyu-memgate/memories')
  assert.equal(route.kind, 'exact')
  assert.equal(route.auth, 'required')
  assert.equal(route.path, '/feiyu-memgate/memories')
  const guest = await memories(route, { action: 'list' }, { peer: { principal: { kind: 'guest' } } })
  assert.equal(guest.status, 403)
  assert.deepEqual(answerOf(guest), { code: 'forbidden', message: 'owner access required' })
  assert.equal((await memories(route, { action: 'list' }, { peer: undefined })).status, 503)
  for (const method of ['GET', 'HEAD', 'PUT', 'DELETE', 'PATCH']) {
    const refused = await callRoute(route, { method, peer: OWNER })
    assert.equal(refused.status, 405, method)
    assert.equal(refused.headers.allow, 'POST')
    if (method !== 'HEAD') assert.deepEqual(answerOf(refused), { code: 'method-not-allowed' })
  }
  assert.equal(memoryCalls(clients), 0, 'no refusal reached the gateway')
  const ok = await memories(route, { action: 'list' })
  assert.equal(ok.status, 200)
  assert.equal(ok.headers['cache-control'], 'no-store')
  assert.equal(ok.headers['content-type'], 'application/json; charset=utf-8')
})

test('the memories route: list sends the account and only the keys given, and passes the answer on', async () => {
  const { route, clients, host } = memoriesSetup({ handlers: { listMemories: async () => ({ ...LISTING, secret: 'dropped' }) } })
  const answer = await memories(route, { action: 'list' })
  assert.equal(answer.status, 200)
  assert.deepEqual(answerOf(answer), LISTING)
  assert.deepEqual(clients.calls.listMemories[0].opts, { speaker: 'dsh:local' })
  await memories(route, { action: 'list', query: '杭州', source: 'memories', offset: 40, limit: 50, extra: 'ignored' })
  assert.deepEqual(clients.calls.listMemories[1].opts, { speaker: 'dsh:local', query: '杭州', source: 'memories', offset: 40, limit: 50 })
  await memories(route, { action: 'list', query: '', offset: 0, limit: 1 })
  assert.deepEqual(clients.calls.listMemories[2].opts, { speaker: 'dsh:local', query: '', offset: 0, limit: 1 })
  assert.equal(host.logs.length, 0, 'nothing about the memories or the query is logged')
})

test('the memories route: the account is the one of the setting', async () => {
  const { route, clients } = memoriesSetup({ values: { advanced: { language: 'en', speakerAccount: 'dsh:fish' } } })
  await memories(route, { action: 'list' })
  await memories(route, { action: 'get', source: 'memories', id: 'm-1' })
  await memories(route, { action: 'cues', source: 'memories', id: 'm-1', cues: [] })
  assert.deepEqual([clients.calls.listMemories[0].opts.speaker, clients.calls.getMemory[0].opts.speaker, clients.calls.setCues[0].opts.speaker], ['dsh:fish', 'dsh:fish', 'dsh:fish'])
})

test('the memories route: get sends the source and id and answers the memory', async () => {
  const { route, clients, host } = memoriesSetup({ handlers: { getMemory: async () => ({ ok: true, memory: WHOLE_MEMORY }) } })
  const answer = await memories(route, { action: 'get', source: 'memories', id: 'm-1' })
  assert.equal(answer.status, 200)
  assert.deepEqual(answerOf(answer), { ok: true, memory: WHOLE_MEMORY })
  assert.deepEqual(clients.calls.getMemory[0].opts, { speaker: 'dsh:local', source: 'memories', id: 'm-1' })
  assert.equal(host.logs.length, 0)
})

test('the memories route: cues sends the list (an empty one removes) and answers the cues now stored', async () => {
  const { route, clients, host } = memoriesSetup({ handlers: { setCues: async (opts) => ({ ok: true, cues: opts.cues }) } })
  assert.deepEqual(answerOf(await memories(route, { action: 'cues', source: 'memories', id: 'm-1', cues: ['rain', 'umbrella'] })), { ok: true, cues: ['rain', 'umbrella'] })
  assert.deepEqual(answerOf(await memories(route, { action: 'cues', source: 'memories', id: 'm-1', cues: [] })), { ok: true, cues: [] })
  assert.deepEqual(clients.calls.setCues.map((c) => c.opts), [
    { speaker: 'dsh:local', source: 'memories', id: 'm-1', cues: ['rain', 'umbrella'] },
    { speaker: 'dsh:local', source: 'memories', id: 'm-1', cues: [] },
  ])
  assert.equal(host.logs.length, 0)
})

test('the memories route: what could not be done is a 200 with a code, and anything new reads as failed', async () => {
  const all = { listMemories: ['unsupported', 'failed'], getMemory: ['unsupported', 'unknown', 'failed'], setCues: ['unsupported', 'unknown', 'cannot', 'failed'] }
  const bodies = {
    listMemories: { action: 'list' },
    getMemory: { action: 'get', source: 'memories', id: 'm-1' },
    setCues: { action: 'cues', source: 'memories', id: 'm-1', cues: ['a'] },
  }
  for (const [name, codes] of Object.entries(all)) {
    for (const code of codes) {
      const { route } = memoriesSetup({ handlers: { [name]: async () => ({ ok: false, code }) } })
      const response = await memories(route, bodies[name])
      assert.equal(response.status, 200)
      assert.deepEqual(answerOf(response), { ok: false, code }, `${name} ${code}`)
    }
    for (const odd of [{ ok: false, code: 'something-new' }, { ok: false }, null, undefined, { ok: 'yes' }]) {
      const { route } = memoriesSetup({ handlers: { [name]: async () => odd } })
      assert.deepEqual(answerOf(await memories(route, bodies[name])), { ok: false, code: 'failed' }, `${name} ${JSON.stringify(odd)}`)
    }
  }
  // A code that belongs to another action is not passed on.
  const { route } = memoriesSetup({ handlers: { listMemories: async () => ({ ok: false, code: 'cannot' }) } })
  assert.deepEqual(answerOf(await memories(route, { action: 'list' })), { ok: false, code: 'failed' })
})

test('the memories route: no gateway yet is unavailable, whatever the action, and nothing is called', async () => {
  const none = memoriesSetup({ values: { external: { url: '', token: '' } } })
  for (const body of [{ action: 'list' }, { action: 'get', source: 'memories', id: 'm-1' }, { action: 'cues', source: 'memories', id: 'm-1', cues: [] }]) {
    const response = await memories(none.route, body)
    assert.equal(response.status, 200)
    assert.deepEqual(answerOf(response), { ok: false, code: 'unavailable' }, body.action)
  }
  assert.equal(memoryCalls(none.clients), 0)
  // A body that does not fit is refused first, with or without a gateway.
  assert.equal((await memories(none.route, { action: 'nope' })).status, 400)
})

test('the memories route: an exception is failed and logs its kind only', async () => {
  const secret = 'Has a secret black cat'
  const boom = async () => { throw new TypeError(`broke on ${secret}`) }
  const { route, host } = memoriesSetup({ handlers: { listMemories: boom, getMemory: boom, setCues: boom } })
  for (const body of [{ action: 'list', query: secret }, { action: 'get', source: 'memories', id: 'secret-id' }, { action: 'cues', source: 'memories', id: 'secret-id', cues: [secret.slice(0, 30)] }]) {
    const response = await memories(route, body)
    assert.equal(response.status, 200)
    assert.deepEqual(answerOf(response), { ok: false, code: 'failed' })
  }
  const warned = host.logs.filter((l) => l.level === 'warn').map((l) => l.text)
  assert.equal(warned.length, 3)
  for (const text of warned) assert.ok(/memories/.test(text) && !text.includes('secret') && !text.includes('dsh:local'), text)
})

test('the memories route: a body that does not fit is a 400 bad-request and never reaches the gateway', async () => {
  const { route, clients } = memoriesSetup()
  const good = { source: 'memories', id: 'm-1' }
  const bodies = [
    {}, [], 'list', null, 7, { action: 'delete' }, { action: 5 }, { action: 'LIST' }, { action: undefined },
    { action: 'list', query: 5 }, { action: 'list', query: null }, { action: 'list', query: 'q'.repeat(201) }, { action: 'list', source: 5 }, { action: 'list', source: '' }, { action: 'list', source: null }, { action: 'list', source: 's'.repeat(129) },
    { action: 'list', offset: -1 }, { action: 'list', offset: 1.5 }, { action: 'list', offset: '1' }, { action: 'list', offset: null }, { action: 'list', offset: true }, { action: 'list', offset: 1000001 },
    { action: 'list', limit: 0 }, { action: 'list', limit: 51 }, { action: 'list', limit: 2.5 }, { action: 'list', limit: '5' }, { action: 'list', limit: null },
    { action: 'get' }, { action: 'get', ...good, id: '' }, { action: 'get', ...good, id: 5 }, { action: 'get', ...good, source: '' }, { action: 'get', ...good, source: ['memories'] },
    { action: 'get', ...good, source: 's'.repeat(129) }, { action: 'get', ...good, id: 'i'.repeat(513) }, { action: 'get', source: 'memories' },
    { action: 'cues', ...good }, { action: 'cues', ...good, cues: null }, { action: 'cues', ...good, cues: 'tea' }, { action: 'cues', ...good, cues: { 0: 'tea', length: 1 } },
    { action: 'cues', ...good, cues: ['a', 'b', 'c', 'd', 'e', 'f', 'g'] }, { action: 'cues', ...good, cues: [5] }, { action: 'cues', ...good, cues: [null] }, { action: 'cues', ...good, cues: [''] },
    { action: 'cues', ...good, cues: ['   '] }, { action: 'cues', ...good, cues: ['x'.repeat(61)] }, { action: 'cues', ...good, cues: ['two\nlines'] },
    { action: 'cues', ...good, id: '', cues: [] }, { action: 'cues', ...good, source: 5, cues: [] }, { action: 'cues', cues: [] },
  ]
  for (const body of bodies) {
    const response = await memories(route, body)
    assert.equal(response.status, 400, JSON.stringify(body)?.slice(0, 80))
    assert.deepEqual(answerOf(response), { code: 'bad-request' })
  }
  assert.equal(memoryCalls(clients), 0)
  // The limits themselves are fine, counted in code points.
  for (const body of [
    { action: 'list', query: 'q'.repeat(200) }, { action: 'list', query: '茶'.repeat(200) }, { action: 'list', source: '茶'.repeat(128) }, { action: 'list', offset: 1000000, limit: 50 }, { action: 'list', limit: 1 },
    { action: 'get', source: '茶'.repeat(128), id: '茶'.repeat(512) }, { action: 'cues', source: 's'.repeat(128), id: 'i'.repeat(512), cues: ['a', 'b', 'c', 'd', 'e', '茶'.repeat(60)] },
  ]) assert.equal((await memories(route, body)).status, 200, JSON.stringify(body).slice(0, 60))
  assert.equal(clients.calls.listMemories.length, 5)
  assert.equal(clients.calls.getMemory.length, 1)
  assert.equal(clients.calls.setCues.length, 1)
})

test('the memories route: 415 for another content type, 413 above 8 KiB, 400 bad-json for text that is not JSON', async () => {
  const { route, clients } = memoriesSetup()
  const wrongType = await callRoute(route, { method: 'POST', peer: OWNER, headers: { 'content-type': 'text/plain' }, body: '{}' })
  assert.deepEqual([wrongType.status, answerOf(wrongType).code], [415, 'unsupported-media-type'])
  const big = await callRoute(route, { method: 'POST', peer: OWNER, headers: { 'content-type': 'application/json' }, body: JSON.stringify({ action: 'list', query: 'a'.repeat(9000) }) })
  assert.deepEqual([big.status, answerOf(big).code], [413, 'too-large'])
  const broken = await callRoute(route, { method: 'POST', peer: OWNER, headers: { 'content-type': 'application/json' }, body: '{nope' })
  assert.deepEqual([broken.status, answerOf(broken).code], [400, 'bad-json'])
  assert.equal(memoryCalls(clients), 0)
})

test('the memories route: the status route stays free of memory text, whatever the memories route has read', async () => {
  const { host, route, plugin } = memoriesSetup({ handlers: { listMemories: async () => LISTING, getMemory: async () => ({ ok: true, memory: WHOLE_MEMORY }) } })
  await plugin.settled()
  await memories(route, { action: 'list', query: 'oolong' })
  await memories(route, { action: 'get', source: 'memories', id: 'm-1' })
  const status = await callRoute(host.routes.get(STATUS_PATH), { peer: OWNER })
  for (const text of [WHOLE_MEMORY.text, 'm-1', 'oolong', 'dsh:local']) assert.ok(!status.body.includes(text), text)
})

test('a broken probe or count degrades to unknown values', async () => {
  const { host } = setup({
    services: ['webServer'],
    deps: {
      createGatewayManager: fakeManagers().createGatewayManager, // a gateway that has not found its interpreter yet
      findPython: async () => { throw new Error('probe broke') },
    },
  })
  const ok = await callRoute(host.routes.get(STATUS_PATH), { peer: OWNER })
  assert.equal(ok.status, 200)
  const body = JSON.parse(ok.body)
  assert.deepEqual(body.python, { found: false })
  assert.equal(body.store.count, null)
  const counted = setup({ services: ['webServer'], deps: { countMemories: async () => { throw new Error('count broke') } } })
  assert.equal(JSON.parse((await callRoute(counted.host.routes.get(STATUS_PATH), { peer: OWNER })).body).store.count, null)
})

// ------------------------------------------------------------------ the embedding add-on

test('auto follows the add-on: it appears, changes model in place, goes away', async () => {
  const { host, managers, plugin } = setup({ deps: { embedPollMs: 20 } })
  await plugin.settled()
  assert.equal(managers.created.length, 1)
  assert.equal(managers.created[0].store().tier, 'keyword')

  host.provide(EMBED_SERVICE, addon({ state: 'loading' }))
  await plugin.settled()
  assert.equal(managers.created.length, 1, 'a loading add-on changes nothing')

  host.replace(EMBED_SERVICE, addon()) // the add-on replaces its value with ctx.set: no event
  await tick(80)
  await plugin.settled()
  assert.equal(managers.created.length, 2, 'the poll noticed the ready add-on')
  const local = managers.created[1]
  assert.equal(managers.created[0].stopped, 1)
  assert.equal(local.store().tier, 'local')
  assert.equal(local.store().env[EMBEDDINGS_KEY_ENV], ADDON_KEY)
  assert.equal(local.options.facts.embed.model, 'bge-small-zh-v1.5')

  host.replace(EMBED_SERVICE, addon({ models: [{ id: 'another', installed: true, active: false }] }))
  await tick(80)
  assert.equal(managers.created.length, 2, 'a display-only change restarts nothing')

  host.replace(EMBED_SERVICE, addon({ model: 'bge-m3', fingerprint: 'bge-m3|f16|aaaaaaaaaaaa' }))
  await tick(80)
  await plugin.settled()
  assert.equal(managers.created.length, 3, 'a new model restarts the gateway on its own index')
  assert.notEqual(managers.created[2].store().table.path, local.store().table.path)

  host.unprovide(EMBED_SERVICE)
  await plugin.settled()
  assert.equal(managers.created.length, 4)
  assert.equal(managers.created[3].store().tier, 'keyword', 'back to keyword, whose file was never touched')
  await host.unload()
})

test('the add-on update event drives restarts without any poll (SERVICE.md model switch)', async () => {
  const { host, managers, plugin } = setup() // embedPollMs: 0
  await plugin.settled()
  host.provide(EMBED_SERVICE, addon({ loaded: true }))
  await plugin.settled()
  assert.equal(managers.created.length, 2)
  assert.equal(managers.created[1].store().tier, 'local')

  // As the add-on does it: set the value (silent), then emit the event with the new snapshot.
  const announce = (snapshot) => {
    host.replace(EMBED_SERVICE, snapshot)
    host.emit('feiyu-memgate-embed/update', snapshot)
  }
  announce(addon({ loaded: false })) // idle unload: still ready
  announce(addon({ loaded: false, downloading: 'bge-m3' }))
  await plugin.settled()
  assert.equal(managers.created.length, 2, 'unload and download progress restart nothing')

  // A switch keeps url and key; model, fingerprint and state change.
  const m3 = { model: 'bge-m3', fingerprint: 'bge-m3|f16|bbbbbbbbbbbb', dimensions: 1024 }
  announce(addon({ ...m3, state: 'loading' }))
  await plugin.settled()
  assert.equal(managers.created.length, 3)
  assert.equal(managers.created[2].store().tier, 'keyword', 'auto uses keyword while the new model loads')
  announce(addon({ ...m3, loaded: true }))
  await plugin.settled()
  assert.equal(managers.created.length, 4)
  const local = managers.created[3].store()
  assert.equal(local.tier, 'local')
  assert.match(local.table.path, /memories-local-bge-m3-[0-9a-f]{12}\.db$/)
  assert.notEqual(local.table.path, managers.created[1].store().table.path)
  assert.equal(local.env[EMBEDDINGS_KEY_ENV], ADDON_KEY, 'the key reaches the gateway through its environment')
  assert.equal(JSON.stringify(local.table).includes(ADDON_KEY), false, 'and never its configuration')

  announce(addon({ ...m3, state: 'error', error: 'crashed', url: null, key: null }))
  await plugin.settled()
  assert.equal(managers.created.length, 5)
  assert.equal(managers.created[4].store().tier, 'keyword')
  assert.equal((await plugin.status()).embed.error, 'crashed')
  await host.unload()
})

test('an explicit local tier waits for the add-on; external mode ignores it', async () => {
  const waiting = setup({ values: { retrieval: { tier: 'local' } } })
  await waiting.plugin.settled()
  assert.equal(waiting.managers.created.length, 1)
  assert.deepEqual(waiting.managers.created[0].store().missing, ['dsh-feiyu-memgate-embed (ready)'])
  waiting.host.provide(EMBED_SERVICE, addon())
  await waiting.plugin.settled()
  assert.equal(waiting.managers.created.length, 2)
  assert.equal(waiting.managers.created[1].store().tier, 'local')

  const external = setup({ values: { gateway: { mode: 'external' }, external: { url: 'http://127.0.0.1:9', token: 'fake-token-for-tests-only' } } })
  external.host.provide(EMBED_SERVICE, addon())
  await external.plugin.settled()
  assert.equal(external.managers.created.length, 0)
  const status = await external.plugin.status()
  assert.equal(status.retrieval.active, null)
  assert.equal(status.embed.state, 'ready')
  assert.ok(!JSON.stringify(status).includes(ADDON_KEY) && !JSON.stringify(status).includes('43123'), 'no add-on key or address in the status')
})

// ------------------------------------------------------------------ copy into the vector store

function fakeMigrations(results) {
  const runs = []
  const runMigration = (options) => {
    const result = results[Math.min(runs.length, results.length - 1)]
    let stopped = false
    const entry = { options, stopped: () => stopped }
    runs.push(entry)
    options.onProgress({ state: 'running', total: result.total, copied: 0, remaining: result.total })
    return {
      done: Promise.resolve().then(() => {
        options.onProgress(result)
        return result
      }),
      stop: async () => { stopped = true },
    }
  }
  return { runs, runMigration }
}

test('a vector tier copies the keyword store in bounded steps while they make progress', async () => {
  const migrations = fakeMigrations([
    { state: 'partial', total: 5, copied: 2, remaining: 3 },
    { state: 'partial', total: 5, copied: 4, remaining: 1 },
    { state: 'done', total: 5, copied: 5, remaining: 0 },
  ])
  const { host, managers, plugin } = setup({ deps: { runMigration: migrations.runMigration, migration: { pauseMs: 5, maxItems: 2 } } })
  host.provide(EMBED_SERVICE, addon())
  await plugin.settled()
  await tick(60)
  assert.equal(migrations.runs.length, 3)
  const first = migrations.runs[0].options
  assert.equal(first.python, PYTHON)
  assert.equal(first.maxItems, 2)
  assert.equal(first.target.tier, 'local')
  assert.equal(first.target.id, managers.created.at(-1).store().id)
  assert.match(first.source, /memories\.db$/)
  assert.equal(first.dataDir, managers.created.at(-1).dataDir)
  assert.deepEqual(plugin.migration(), { state: 'done', total: 5, copied: 5, remaining: 0, target: first.target.id })
  const status = await plugin.status()
  assert.equal(status.migration.state, 'done')
  await host.unload()
})

test('no copy for the keyword tier, with the switch off, or twice for one gateway; switching off stops it', async () => {
  const keyword = fakeMigrations([{ state: 'done', total: 0, copied: 0, remaining: 0 }])
  const a = setup({ deps: { runMigration: keyword.runMigration } })
  await a.plugin.settled()
  assert.equal(keyword.runs.length, 0)

  const off = fakeMigrations([{ state: 'done', total: 0, copied: 0, remaining: 0 }])
  const b = setup({ values: { modules: { migrateOnTierChange: false } }, deps: { runMigration: off.runMigration } })
  b.host.provide(EMBED_SERVICE, addon())
  await b.plugin.settled()
  assert.equal(off.runs.length, 0)

  // A step that never ends: switching the copy off stops it.
  const hanging = []
  const c = setup({
    deps: {
      runMigration: (options) => {
        let stopped = false
        hanging.push({ options, stopped: () => stopped })
        return { done: new Promise(() => {}), stop: async () => { stopped = true } }
      },
    },
  })
  c.host.provide(EMBED_SERVICE, addon())
  await c.plugin.settled()
  c.host.emit('loader/volatile-update', [['modules']])
  assert.equal(hanging.length, 1, 'one copy per gateway, however often settings arrive')
  c.config.modules.set({ migrateOnTierChange: false })
  c.host.emit('loader/volatile-update', [['modules']])
  assert.equal(hanging[0].stopped(), true)
})

test('a failed copy is logged by kind and waits for the next gateway start', async () => {
  const migrations = fakeMigrations([{ state: 'failed', total: 3, copied: 1, remaining: 2, kind: 'BackendError' }])
  const { host, plugin } = setup({ deps: { runMigration: migrations.runMigration, migration: { pauseMs: 5 } } })
  host.provide(EMBED_SERVICE, addon())
  await plugin.settled()
  await tick(30)
  assert.equal(migrations.runs.length, 1)
  assert.ok(host.logs.some((l) => l.level === 'warn' && /stopped \(BackendError\)/.test(l.text)))
  assert.equal(plugin.migration().state, 'failed')
})

// ------------------------------------------------------------------ hybrid

const ENDPOINT = { tier: 'endpoint', url: 'http://127.0.0.1:9/v1', model: 'bge-m3' }
const toggle = (host, config, hybrid) => {
  config.retrieval.set({ ...config.retrieval.get(), hybrid })
  host.emit('loader/volatile-update', [['retrieval', 'hybrid']])
}

test('switching retrieval.hybrid restarts the gateway under a vector tier, and not under keyword', async () => {
  const vector = setup({ values: { retrieval: ENDPOINT } })
  await vector.plugin.settled()
  assert.equal(vector.managers.created.length, 1)
  toggle(vector.host, vector.config, true)
  await vector.plugin.settled()
  assert.equal(vector.managers.created.length, 2)
  assert.equal(vector.managers.created[0].stopped, 1)
  assert.equal(vector.managers.created[1].store().hybrid, true)
  toggle(vector.host, vector.config, true)
  await vector.plugin.settled()
  assert.equal(vector.managers.created.length, 2, 'the same value does nothing')
  toggle(vector.host, vector.config, false)
  await vector.plugin.settled()
  assert.equal(vector.managers.created.length, 3)
  assert.equal(vector.managers.created[2].store().hybrid, false)

  const keyword = setup({ values: { retrieval: { tier: 'keyword' } } })
  await keyword.plugin.settled()
  toggle(keyword.host, keyword.config, true)
  await keyword.plugin.settled()
  assert.equal(keyword.managers.created.length, 1, 'under keyword the switch changes nothing the gateway runs')

  // auto resolves to keyword until the add-on is ready: no restart for the switch; then hybrid follows.
  const auto = setup()
  await auto.plugin.settled()
  toggle(auto.host, auto.config, true)
  await auto.plugin.settled()
  assert.equal(auto.managers.created.length, 1)
  auto.host.provide(EMBED_SERVICE, addon())
  await auto.plugin.settled()
  assert.equal(auto.managers.created.length, 2)
  assert.equal(auto.managers.created[1].store().tier, 'local')
  assert.equal(auto.managers.created[1].store().hybrid, true)
})

test('status reports the hybrid switch and the store files; the count comes from the vector file', async () => {
  const counted = []
  const { plugin } = setup({
    services: ['webServer'],
    values: { retrieval: { ...ENDPOINT, hybrid: true } },
    deps: { countMemories: async ({ file }) => { counted.push(file); return 7 } },
  })
  await plugin.settled()
  const status = await plugin.status()
  assert.deepEqual(status.retrieval.hybrid, { setting: true, active: true })
  const { store } = status
  assert.equal(store.type, 'hybrid')
  assert.equal(store.hybrid, true)
  assert.equal(store.tier, 'endpoint')
  assert.match(store.file, /^memories-endpoint-bge-m3\.db$/)
  assert.equal(store.keywordFile, 'memories-endpoint-bge-m3-keywords.db')
  assert.equal(store.count, 7)
  assert.equal(counted.length, 1)
  assert.match(counted[0].replaceAll('\\', '/'), /\/memories-endpoint-bge-m3\.db$/, 'counted in the vector file')
  assert.ok(!JSON.stringify(status).includes('/fake-data'), 'folders stay out of the status')

  // The switch is on but does nothing under keyword.
  const keyword = setup({ values: { retrieval: { tier: 'keyword', hybrid: true } } })
  await keyword.plugin.settled()
  const plain = await keyword.plugin.status()
  assert.deepEqual(plain.retrieval.hybrid, { setting: true, active: false })
  assert.equal(plain.store.hybrid, false)
  assert.equal(plain.store.keywordFile, undefined)
  assert.equal(plain.store.type, 'sqlite')

  // External mode: the bundled gateway is not in use.
  const external = setup({ values: { retrieval: { ...ENDPOINT, hybrid: true }, gateway: { mode: 'external' } } })
  const outside = await external.plugin.status()
  assert.deepEqual(outside.retrieval.hybrid, { setting: true, active: false })
  assert.equal(outside.store, null)
})

test('/memgate set retrieval.hybrid on restarts a vector tier and the status line shows it', async () => {
  const { host, config, managers, plugin } = setup({ services: ['commands', 'settings'], values: { retrieval: ENDPOINT } })
  await plugin.settled()
  const reply = await run(host, 'set retrieval.hybrid on')
  assert.equal(reply.kind, 'success')
  assert.equal(config.retrieval.get().hybrid, true)
  await plugin.settled()
  assert.equal(managers.created.length, 2)
  const status = await run(host, 'status')
  assert.match(status.text, /Retrieval: endpoint → endpoint \+ keyword \(hybrid\)/)
  assert.match(status.text, /Store: hybrid, memories-endpoint-bge-m3\.db \+ memories-endpoint-bge-m3-keywords\.db, 12 memories/)
  assert.match((await run(host, 'tiers')).text, /Hybrid .*: on\./)
})

test('the copy target keeps its store id, so its state file does not change when hybrid is switched on', async () => {
  const migrations = []
  const runMigration = (options) => {
    migrations.push(options)
    return { done: Promise.resolve({ state: 'done', total: 0, copied: 0, remaining: 0 }), stop: async () => {} }
  }
  const { host, config, plugin } = setup({ values: { retrieval: ENDPOINT }, deps: { runMigration } })
  await plugin.settled()
  await tick(20)
  assert.equal(migrations.length, 1)
  toggle(host, config, true)
  await plugin.settled()
  await tick(20)
  assert.equal(migrations.length, 2)
  const [plain, hybrid] = migrations.map((m) => m.target)
  assert.equal(plain.table.type, 'embedding')
  assert.equal(hybrid.table.type, 'hybrid')
  assert.equal(hybrid.id, plain.id)
  assert.equal(migrationStateFile(migrations[1].dataDir, hybrid.id), migrationStateFile(migrations[0].dataDir, plain.id))
  assert.equal(hybrid.mirror.keyword.path, keywordIndexFile(migrations[1].dataDir, plain.id))
})

test('the trial route asks with the speaker account of the settings, and with dsh:local when the setting is not an account', async () => {
  for (const [speakerAccount, expected] of [['dsh:desk-2', 'dsh:desk-2'], ['desk-2', 'dsh:local'], ['', 'dsh:local']]) {
    const { route, clients } = trialSetup({ handlers: { explain: async () => EXPLAINED }, values: { advanced: { language: 'en', speakerAccount } } })
    const response = await ask(route, 'What tea do I like in the morning?')
    assert.equal(response.status, 200)
    assert.equal(clients.calls.explain[0].opts.speaker, expected)
    assert.ok(!response.body.includes(expected), 'the account is not part of the answer')
  }
})

test('the identity key of the managed gateway is in no route answer, no status and no log line of the plugin', async (t) => {
  const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'dsh-memgate-key-'))
  t.after(() => fs.rmSync(dataDir, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 }))
  const planted = 'beef'.repeat(16)
  fs.writeFileSync(path.join(dataDir, 'identity.key'), planted)
  // The real manager over a fake interpreter and a gateway process that never answers: the key is read and handed over.
  const handed = []
  const spawnImpl = (command, args, options) => {
    handed.push(options.env.FEIYU_MEMGATE_IDENTITY_KEY)
    const child = new EventEmitter()
    Object.assign(child, { exitCode: null, signalCode: null, pid: 0, unref() {}, kill() { child.exitCode = 0; setImmediate(() => child.emit('exit', 0)) } })
    child.stdin = Object.assign(new EventEmitter(), { end() {}, write() {}, unref() {} })
    child.stdout = Object.assign(new EventEmitter(), { unref() {} })
    child.stderr = Object.assign(new EventEmitter(), { unref() {} })
    return child
  }
  const { host, plugin } = setup({
    services: ['webServer', 'commands'],
    values: { gateway: { dataDir } },
    deps: { createGatewayManager: (options) => createGatewayManager({ ...options, spawnImpl, healthTimeoutMs: 50, maxRestarts: 0 }) },
  })
  await plugin.settled()
  await plugin.gateway().ready()
  assert.equal(handed[0], planted, 'the gateway got the key')
  const seen = []
  seen.push(JSON.stringify(await plugin.status()))
  seen.push(JSON.stringify(plugin.migration()))
  for (const path of [STATUS_PATH, TRY_PATH, MODELS_PATH, CHANGELOG_PATH, CORE_PATH, MEMORIES_PATH]) {
    const route = host.routes.get(path)
    for (const method of ['GET', 'POST']) {
      const answer = await callRoute(route, { method, peer: OWNER, headers: { 'content-type': 'application/json' }, body: JSON.stringify({ query: 'What tea do I like in the morning?' }) })
      seen.push(answer.body, JSON.stringify(answer.headers))
    }
  }
  seen.push(JSON.stringify(await run(host, 'status')))
  seen.push(host.logs.map((entry) => entry.text).join('\n'))
  seen.push(fs.readFileSync(path.join(dataDir, 'gateway.log'), 'utf8'))
  for (const text of seen) assert.ok(!String(text).includes(planted), 'the key is nowhere')
  await plugin.gateway().stop()
})

test('the trial route: the excerpt of a delivered candidate reaches the page as it came', async () => {
  const excerpt = { start: 2210, end: 2790, of: 4100 }
  const answer = { ...EXPLAINED, candidates: [{ ...EXPLAINED.candidates[0], excerpt }] }
  const { route } = trialSetup({ handlers: { explain: async () => answer } })
  const body = JSON.parse((await ask(route, 'What tea do I like in the morning?')).body)
  assert.deepEqual(body.candidates[0].excerpt, excerpt)
})

test('the trial route: a candidate found through a cue reaches the page with via "cue"', async () => {
  const answer = { ...EXPLAINED, candidates: [{ ...EXPLAINED.candidates[0], via: 'cue' }] }
  const { route } = trialSetup({ handlers: { explain: async () => answer } })
  const body = JSON.parse((await ask(route, 'It is so hot lately')).body)
  assert.equal(body.candidates[0].via, 'cue')
})

test('switching advanced.toolReplaces restarts the managed gateway with replace = true for its client, and the same value does not', async () => {
  const { host, config, managers, plugin } = setup({ services: ['commands', 'settings'], entryId: 'memory-row' })
  await plugin.settled()
  assert.equal(managers.created.length, 1)
  assert.equal(managers.created[0].options.settings.advanced.toolReplaces, false)
  config.advanced.set({ ...config.advanced.get(), toolReplaces: true })
  host.emit('loader/volatile-update', [['advanced', 'toolReplaces']])
  await plugin.settled()
  assert.equal(managers.created.length, 2)
  assert.equal(managers.created[0].stopped, 1)
  assert.equal(managers.created[1].options.settings.advanced.toolReplaces, true)
  host.emit('loader/volatile-update', [['advanced', 'toolReplaces']])
  await plugin.settled()
  assert.equal(managers.created.length, 2, 'the same value does nothing')
  const reply = await run(host, 'set advanced.toolReplaces off')
  assert.equal(reply.kind, 'success')
  await plugin.settled()
  assert.equal(managers.created.length, 3, 'set through the command restarts it too')
  assert.equal(managers.created[2].options.settings.advanced.toolReplaces, false)
})

test('the memories route: replaced takes the mark off one memory (by is null, the only thing the page can ask) and answers the mark now stored', async () => {
  const { route, clients, host } = memoriesSetup({ handlers: { setReplaced: async () => ({ ok: true, by: null }) } })
  const response = await memories(route, { action: 'replaced', source: 'memories', id: 'm-1', by: null })
  assert.equal(response.status, 200)
  assert.deepEqual(answerOf(response), { ok: true, by: null })
  assert.deepEqual(clients.calls.setReplaced.map((c) => c.opts), [{ speaker: 'dsh:local', source: 'memories', id: 'm-1', by: null }])
  assert.equal(host.logs.length, 0)
  const { route: other, clients: otherClients } = memoriesSetup({ values: { advanced: { language: 'en', speakerAccount: 'dsh:fish' } } })
  await memories(other, { action: 'replaced', source: 'memories', id: 'm-1', by: null })
  assert.equal(otherClients.calls.setReplaced[0].opts.speaker, 'dsh:fish')
})

test('the memories route: replaced says unsupported, unknown, cannot or failed as the client does, anything new as failed; no gateway is unavailable', async () => {
  const body = { action: 'replaced', source: 'memories', id: 'm-1', by: null }
  for (const code of ['unsupported', 'unknown', 'cannot', 'failed']) {
    const { route } = memoriesSetup({ handlers: { setReplaced: async () => ({ ok: false, code }) } })
    const response = await memories(route, body)
    assert.equal(response.status, 200)
    assert.deepEqual(answerOf(response), { ok: false, code }, code)
  }
  for (const odd of [{ ok: false, code: 'something-new' }, { ok: false }, null, undefined, { ok: 'yes' }]) {
    const { route } = memoriesSetup({ handlers: { setReplaced: async () => odd } })
    assert.deepEqual(answerOf(await memories(route, body)), { ok: false, code: 'failed' }, JSON.stringify(odd))
  }
  const none = memoriesSetup({ values: { external: { url: '', token: '' } } })
  assert.deepEqual(answerOf(await memories(none.route, body)), { ok: false, code: 'unavailable' })
  assert.equal(memoryCalls(none.clients), 0)
  const secret = 'secret-id-9'
  const boom = memoriesSetup({ handlers: { setReplaced: async () => { throw new TypeError(`broke on ${secret}`) } } })
  assert.deepEqual(answerOf(await memories(boom.route, { ...body, id: secret })), { ok: false, code: 'failed' })
  const warned = boom.host.logs.filter((l) => l.level === 'warn').map((l) => l.text)
  assert.equal(warned.length, 1)
  assert.ok(!warned[0].includes('secret') && !warned[0].includes('dsh:local'), warned[0])
})

test('the memories route: a replaced body that does not fit is a 400 and never reaches the gateway: no way to set a mark from the page', async () => {
  const { route, clients } = memoriesSetup()
  const good = { action: 'replaced', source: 'memories', id: 'm-1', by: null }
  const bodies = [
    { action: 'replaced' }, { ...good, by: 'm-2' }, { ...good, by: '' }, { ...good, by: undefined }, { ...good, by: 5 }, { ...good, by: false }, { action: 'replaced', source: 'memories', id: 'm-1' },
    { ...good, id: '' }, { ...good, id: 5 }, { ...good, source: '' }, { ...good, source: 5 }, { ...good, source: 's'.repeat(129) }, { ...good, id: 'i'.repeat(513) },
  ]
  for (const body of bodies) {
    const response = await memories(route, body)
    assert.equal(response.status, 400, JSON.stringify(body))
    assert.deepEqual(answerOf(response), { code: 'bad-request' })
  }
  assert.equal(memoryCalls(clients), 0)
  assert.equal((await memories(route, { ...good, source: 's'.repeat(128), id: '茶'.repeat(512) })).status, 200)
  assert.equal(clients.calls.setReplaced.length, 1)
})
