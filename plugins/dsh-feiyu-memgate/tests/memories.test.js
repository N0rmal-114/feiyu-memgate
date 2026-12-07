// The Memories tab of the settings page: the three calls, the model that turns the memories route's answers
// into rows, paging numbers and the cue editor's rules, the hook that keeps the list, the open memory and the
// cue draft, the tab, its place in the page, and the preview's made-up answers. React is the stand-in of
// tests/helpers/client-harness.js, which has no state; the hook is run with a small state-keeping React of its
// own (hookHost below), as tests/core.test.js does.
import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import { createRequire } from 'node:module'
import { expand, findAll, load, plain, textOf, translatorFor, withClass, withRole } from './helpers/client-harness.js'

const require = createRequire(import.meta.url)
const memories = require('../client/src/model/memories.cjs')
const core = require('../client/src/model/core.cjs')
const { fetchMemories, fetchMemory, postCues, postReplaced } = require('../client/src/net.cjs')
const constants = require('../client/src/constants.cjs')

const tick = () => new Promise((resolve) => setImmediate(resolve))
const LANGS = ['en', 'zh']
const shared = load()

// ------------------------------------------------------------------ the three calls

test('the constants: a document-relative route, twenty to a page, the limits of the gateway', () => {
  assert.equal(constants.MEMORIES_ROUTE, 'feiyu-memgate/memories')
  assert.equal(constants.MEMORIES_PAGE, 20)
  assert.equal(constants.MEMORIES_QUERY_MAX_CHARS, 200)
  assert.equal(constants.MAX_CUES, 6)
  assert.equal(constants.MAX_CUE_CHARS, 60)
})

test('fetchMemories(), fetchMemory() and postCues(): POST to the memories route with the action, the conventions of the file, the parsed body; nothing goes into the address', async () => {
  const calls = []
  const fetchImpl = async (route, init) => {
    calls.push({ route, init })
    return { ok: true, status: 200, json: async () => ({ ok: true }) }
  }
  assert.deepEqual(await fetchMemories(fetchImpl, { query: '杭州', source: 'memories', offset: 40, limit: 20 }), { ok: true })
  assert.deepEqual(await fetchMemories(fetchImpl, { offset: 0, limit: 20 }), { ok: true })
  assert.deepEqual(await fetchMemory(fetchImpl, { source: 'memories', id: 'm 1/ä?x=1' }), { ok: true })
  assert.deepEqual(await postCues(fetchImpl, { source: 'memories', id: 'm-1', cues: ['rain', 'umbrella'] }), { ok: true })
  assert.deepEqual(calls.map((call) => JSON.parse(call.init.body)), [
    { action: 'list', query: '杭州', source: 'memories', offset: 40, limit: 20 },
    { action: 'list', offset: 0, limit: 20 },
    { action: 'get', source: 'memories', id: 'm 1/ä?x=1' },
    { action: 'cues', source: 'memories', id: 'm-1', cues: ['rain', 'umbrella'] },
  ])
  for (const call of calls) {
    assert.equal(call.route, 'feiyu-memgate/memories', 'the route is the same for every call: no query, no id in the address')
    assert.equal(call.init.method, 'POST')
    assert.equal(call.init.credentials, 'same-origin')
    assert.equal(call.init.headers['content-type'], 'application/json')
  }
  for (const call of [(f) => fetchMemories(f, {}), (f) => fetchMemory(f, { source: 's', id: 'i' }), (f) => postCues(f, { source: 's', id: 'i', cues: [] })]) {
    await assert.rejects(() => call(async () => ({ ok: false, status: 403 })), (error) => error.code === 'HTTP 403')
    await assert.rejects(() => call(async () => { throw new TypeError('Failed to fetch') }), TypeError)
  }
})

// ------------------------------------------------------------------ model/memories.cjs

const listed = (id, text, extra = {}) => ({ source: 'memories', id, text, length: Array.from(text).length, cut: false, ...extra })
// A page of an answer: three memories of one store, one with cues, one cut, one with a type and an event date.
const PAGE = {
  ok: true,
  memories: [
    listed('m-1', 'Lives in Hangzhou', { date: '2026-12-01', cues: ['home town', 'West Lake'] }),
    listed('m-2', 'A long trip log that goes on', { length: 900, cut: true, date: '2026-11-20' }),
    listed('m-3', 'Moved house', { fields: { kind: 'event', event_date: '2026-10-20' } }),
  ],
  total: 57, offset: 20,
  stores: [{ source: 'memories', count: 57, listable: true, cues: true }],
}
const TWO_STORES = { ...PAGE, stores: [{ source: 'memories', count: 50, listable: true, cues: true }, { source: 'archive', count: null, listable: false, cues: false }] }
const EMPTY_LIST = { ok: true, memories: [], total: 0, offset: 0, stores: [{ source: 'memories', count: 0, listable: true, cues: true }] }

test('rows(): each memory as the list draws it, with the key that names it, the cues and how many', () => {
  const list = plain(memories.rows(PAGE))
  assert.deepEqual(list[0], { key: 'memories\nm-1', source: 'memories', id: 'm-1', text: 'Lives in Hangzhou', length: 17, cut: false, date: '2026-12-01', cues: ['home town', 'West Lake'], cueCount: 2, fields: {} })
  assert.deepEqual([list[1].cut, list[1].length, list[1].cues, list[1].cueCount, list[1].date], [true, 900, [], 0, '2026-11-20'])
  assert.deepEqual([list[2].date, list[2].fields], [null, { kind: 'event', event_date: '2026-10-20' }])
  assert.equal(memories.keyOf('memories', 'm-1'), core.keyOf('memories', 'm-1'), 'the same key as core memory uses, so that the core panel and this list agree')
  assert.deepEqual(plain(memories.rows(null)), [])
  assert.deepEqual(plain(memories.rows({ ok: true })), [])
  assert.deepEqual(plain(memories.rows({ memories: 'x' })), [])
})

test('rows(): what is not a memory is skipped, an odd value is left out, and a length that is missing is the length of the text', () => {
  const odd = plain(memories.rows({ memories: [null, 'x', 5, {}, { source: 'm', id: 'a' }, { source: '', id: 'a', text: 't' }, { source: 'm', id: '', text: 't' }, { source: 'm', id: 'ok', text: 'tea', date: 5, cues: ['a', 7, '', 'b'], cut: 'yes', fields: 'x' }] }))
  assert.equal(odd.length, 1)
  assert.deepEqual(odd[0], { key: 'm\nok', source: 'm', id: 'ok', text: 'tea', length: 3, cut: false, date: null, cues: ['a', 'b'], cueCount: 2, fields: {} })
})

test('stores(), multiStore(), storeLabel() and keepsCues(): the select shows only when there are several, and cues need a store that keeps them', () => {
  assert.deepEqual(plain(memories.stores(TWO_STORES)), TWO_STORES.stores)
  assert.deepEqual(plain(memories.stores({ stores: [null, 'x', { count: 1 }, { source: 'a', count: -1, listable: 'yes', cues: 1 }] })), [{ source: 'a', count: null, listable: false, cues: false }])
  assert.deepEqual(plain(memories.stores(null)), [])
  assert.equal(memories.multiStore(PAGE), false)
  assert.equal(memories.multiStore(TWO_STORES), true)
  assert.equal(memories.multiStore(null), false)
  assert.equal(memories.storeLabel({ source: 'memories', count: 57 }), 'memories · 57')
  assert.equal(memories.storeLabel({ source: 'archive', count: null }), 'archive')
  assert.equal(memories.keepsCues(PAGE, 'memories'), true)
  assert.equal(memories.keepsCues(TWO_STORES, 'archive'), false)
  assert.equal(memories.keepsCues(TWO_STORES, 'unknown-store'), false, 'a store the list did not name keeps nothing as far as the page knows')
  assert.equal(memories.keepsCues(null, 'memories'), false)
})

test('summaryOf(): the count of all, or of what a search found, one or many', () => {
  assert.deepEqual(plain(memories.summaryOf(PAGE, false)), { key: 'memories.total', values: { count: 57 } })
  assert.deepEqual(plain(memories.summaryOf(PAGE, true)), { key: 'memories.found', values: { count: 57 } })
  assert.deepEqual(plain(memories.summaryOf({ ...PAGE, total: 1 }, false)), { key: 'memories.totalOne', values: { count: 1 } })
  assert.deepEqual(plain(memories.summaryOf({ ...PAGE, total: 1 }, true)), { key: 'memories.foundOne', values: { count: 1 } })
  assert.deepEqual(plain(memories.summaryOf(null, false)), { key: 'memories.total', values: { count: 0 } })
  assert.deepEqual(plain(memories.summaryOf({ total: -3 }, false)), { key: 'memories.total', values: { count: 0 } })
})

test('paging(): the numbers of "a to b of N", the offsets of the two buttons, and both off at the ends and while loading', () => {
  assert.equal(memories.PAGE, 20)
  assert.deepEqual(plain(memories.paging(PAGE, false)), { from: 21, to: 23, total: 57, canPrev: true, canNext: true, prev: 0, next: 40 })
  assert.deepEqual(plain(memories.paging({ ...PAGE, offset: 0 }, false)), { from: 1, to: 3, total: 57, canPrev: false, canNext: true, prev: 0, next: 20 })
  assert.deepEqual(plain(memories.paging({ ...PAGE, offset: 40 }, false)), { from: 41, to: 43, total: 57, canPrev: true, canNext: false, prev: 20, next: 60 }, 'the last page: nothing after it')
  assert.equal(memories.paging({ ...PAGE, offset: 30 }, false).prev, 10, 'the page before an unaligned offset is clamped at 0, not negative')
  assert.equal(memories.paging({ ...PAGE, offset: 5 }, false).prev, 0)
  assert.deepEqual([memories.paging(PAGE, true).canPrev, memories.paging(PAGE, true).canNext], [false, false], 'loading')
  assert.deepEqual(plain(memories.paging(EMPTY_LIST, false)), { from: 0, to: 0, total: 0, canPrev: false, canNext: false, prev: 0, next: 20 })
  assert.equal(memories.paging(null, false).total, 0)
  assert.equal(memories.paging({ ...PAGE, total: 41, offset: 20, memories: [] }, false).canNext, true, 'a page whose rows were all taken out by redaction still has a next one')
})

test('listBody(): twenty to a page and only the keys that are set; a search text is trimmed', () => {
  assert.deepEqual(plain(memories.listBody({ query: '', source: null, offset: 0 })), { offset: 0, limit: 20 })
  assert.deepEqual(plain(memories.listBody({ query: '杭州', source: 'memories', offset: 40 })), { query: '杭州', source: 'memories', offset: 40, limit: 20 })
  assert.deepEqual(plain(memories.listBody({})), { offset: 0, limit: 20 })
  assert.deepEqual(plain(memories.listBody({ query: '  tea ', offset: -5 })), { query: 'tea', offset: 0, limit: 20 })
})

test('searchText() and canSearch(): something besides white space, at most 200 characters', () => {
  assert.equal(memories.searchText('  杭州 '), '杭州')
  assert.equal(memories.searchText('茶'.repeat(200)), '茶'.repeat(200))
  for (const bad of ['', '   \n ', '茶'.repeat(201), null, undefined, 5]) {
    assert.equal(memories.searchText(bad), null, String(bad))
    assert.equal(memories.canSearch(bad), false)
  }
  assert.equal(memories.canSearch('tea'), true)
})

test('emptyKey(): the empty store and a search with no match say different things', () => {
  assert.equal(memories.emptyKey(false), 'memories.empty')
  assert.equal(memories.emptyKey(true), 'memories.noMatch')
})

test('errorKey() and cueErrorKey(): a text for every code, and a failure for anything new', () => {
  for (const code of ['unavailable', 'unsupported', 'failed']) assert.equal(memories.errorKey(code), 'memories.' + code)
  for (const odd of ['network', 'HTTP 500', undefined, null, 'constructor', '__proto__', 'unknown', 'cannot']) assert.equal(memories.errorKey(odd), 'memories.failed', String(odd))
  assert.equal(memories.cueErrorKey('unknown'), 'memories.cues.unknown')
  assert.equal(memories.cueErrorKey('cannot'), 'memories.cues.cannot')
  for (const code of ['failed', 'unsupported', 'unavailable', undefined, null, 'constructor', 'HTTP 500']) assert.equal(memories.cueErrorKey(code), 'memories.cues.failed', String(code))
  assert.equal(memories.detailErrorKey('unknown'), 'memories.detailUnknown')
  for (const code of ['failed', 'unsupported', undefined, 'constructor']) assert.equal(memories.detailErrorKey(code), 'memories.detailFailed', String(code))
})

test('cueCountKey(): one cue and several', () => {
  assert.equal(memories.cueCountKey(1), 'memories.cueCountOne')
  for (const n of [2, 3, 6]) assert.equal(memories.cueCountKey(n), 'memories.cueCount')
})

test('detail(): the cut text and the list’s own facts until the whole memory is read, then the whole text and its facts', () => {
  const [one, cut, typed] = memories.rows(PAGE)
  const before = plain(memories.detail(cut, null))
  assert.deepEqual(before, { text: 'A long trip log that goes on', whole: false, cut: true, date: '2026-11-20', facts: [], cues: [], replaced: false })
  const whole = plain(memories.detail(cut, { source: 'memories', id: 'm-2', text: 'A long trip log that goes on and on, in full', length: 44, date: '2026-11-21', cues: ['trip'], fields: { kind: 'plan', event_date: '2027-01-02', origin: 'said' } }))
  assert.deepEqual(whole, {
    text: 'A long trip log that goes on and on, in full', whole: true, cut: false, date: '2026-11-21',
    facts: [{ key: 'trial.kind.plan', values: {} }, { key: 'trial.field.eventDate', values: { date: '2027-01-02' } }], cues: ['trip'], replaced: false,
  })
  assert.deepEqual(plain(memories.detail(typed, null)).facts, [{ key: 'trial.kind.event', values: {} }, { key: 'trial.field.eventDate', values: { date: '2026-10-20' } }], 'the list already carries the fields')
  assert.deepEqual(plain(memories.detail(one, { source: 'memories', id: 'm-1', text: 'Lives in Hangzhou', length: 17 })).cues, [], 'the stored memory is the truth: no cues there, none shown')
  for (const bad of [{ kind: 'nothing-we-know', event_date: '' }, { kind: 5 }, 'x', null]) assert.deepEqual(plain(memories.detail({ ...one, fields: bad }, null)).facts, [], JSON.stringify(bad))
})

test('withCues(): the cues of one row of the answer replaced, nothing else touched', () => {
  const next = memories.withCues(PAGE, 'memories\nm-2', ['trip', 'summer'])
  assert.deepEqual(plain(next.memories[1].cues), ['trip', 'summer'])
  assert.deepEqual(plain(next.memories[0]), plain(PAGE.memories[0]))
  assert.equal(next.total, PAGE.total)
  assert.equal(PAGE.memories[1].cues, undefined, 'the answer it was given is not changed')
  assert.ok(!('cues' in memories.withCues(PAGE, 'memories\nm-1', []).memories[0]), 'no cues is no key')
  assert.equal(memories.withCues(PAGE, 'memories\nnope', ['x']), PAGE, 'a row that is not there: the same answer')
  assert.equal(memories.withCues(null, 'memories\nm-1', ['x']), null)
})

test('the cue editor: adding trims, refuses what the gateway would, never adds a cue twice and stops at six', () => {
  assert.equal(memories.MAX_CUES, 6)
  assert.deepEqual(plain(memories.addCue(['rain'], '  umbrella ')), { cues: ['rain', 'umbrella'], input: '', added: true })
  assert.deepEqual(plain(memories.addCue([], '茶'.repeat(60))), { cues: ['茶'.repeat(60)], input: '', added: true })
  assert.deepEqual(plain(memories.addCue(['rain'], 'rain')), { cues: ['rain'], input: '', added: false }, 'already there: not added again, the box is cleared')
  assert.deepEqual(plain(memories.addCue(['rain'], '  rain ')), { cues: ['rain'], input: '', added: false })
  for (const bad of ['', '   ', '茶'.repeat(61), 'two\nlines', 'a b', 'a\rb']) {
    assert.deepEqual(plain(memories.addCue(['rain'], bad)), { cues: ['rain'], input: bad, added: false }, JSON.stringify(bad))
    assert.equal(memories.canAddCue(['rain'], bad), false, JSON.stringify(bad))
  }
  const six = ['a', 'b', 'c', 'd', 'e', 'f']
  assert.deepEqual(plain(memories.addCue(six, 'g')), { cues: six, input: 'g', added: false }, 'six is the most: what was typed stays')
  assert.equal(memories.canAddCue(six, 'g'), false)
  assert.equal(memories.canAddCue(['a', 'b', 'c', 'd', 'e'], 'f'), true)
  assert.equal(memories.canAddCue(['rain'], 'umbrella'), true)
  assert.equal(memories.isFull(six), true)
  assert.equal(memories.isFull(six.slice(1)), false)
})

test('the cue editor: removing one by position, and save is for a list that differs from what is stored', () => {
  assert.deepEqual(plain(memories.removeCue(['a', 'b', 'c'], 1)), ['a', 'c'])
  assert.deepEqual(plain(memories.removeCue(['a'], 0)), [])
  assert.deepEqual(plain(memories.removeCue(['a', 'b'], 5)), ['a', 'b'], 'a position that is not there changes nothing')
  assert.deepEqual(plain(memories.removeCue(['a', 'b'], -1)), ['a', 'b'])
  assert.equal(memories.sameCues(['a', 'b'], ['a', 'b']), true)
  assert.equal(memories.sameCues(['a', 'b'], ['b', 'a']), false, 'the order is part of the list')
  assert.equal(memories.sameCues([], []), true)
  assert.equal(memories.sameCues(['a'], ['a', 'b']), false)
  assert.equal(memories.canSave(['a'], ['a']), false)
  assert.equal(memories.canSave(['a'], ['a', 'b']), true)
  assert.equal(memories.canSave(['a'], []), true, 'removing every cue is a change: the empty list removes them')
  assert.equal(memories.canSave([], []), false)
  assert.equal(memories.canSave([], ['x']), true)
})

test('storedCues(): the cues a read memory came back with, strings only', () => {
  assert.deepEqual(plain(memories.storedCues({ cues: ['a', 7, '', 'b'] })), ['a', 'b'])
  for (const none of [{}, null, undefined, { cues: 'x' }, 'x']) assert.deepEqual(plain(memories.storedCues(none)), [], String(none))
})

// ------------------------------------------------------------------ the hook

// A page host with state that lives between renders, so that useMemories can be driven the way React drives it.
function hookHost() {
  const slots = []
  let cursor = 0
  let pending = []
  const React = {
    createElement: () => null,
    useState: (init) => {
      const i = cursor++
      if (!slots[i]) slots[i] = { value: typeof init === 'function' ? init() : init }
      const slot = slots[i]
      return [slot.value, (next) => { slot.value = typeof next === 'function' ? next(slot.value) : next }]
    },
    useRef: (value) => {
      const i = cursor++
      if (!slots[i]) slots[i] = { value: { current: value } }
      return slots[i].value
    },
    useEffect: (fn, deps) => {
      const i = cursor++
      const before = slots[i]
      if (!before || !deps || deps.some((d, k) => d !== before.deps[k])) {
        slots[i] = { deps }
        pending.push(() => { slots[i].cleanup = fn() })
      }
    },
  }
  const { internals } = shared.registered.factory((id) => {
    if (id === 'react') return React
    throw new Error('not in the shared module table: ' + id)
  })
  return {
    render(...args) {
      cursor = 0
      pending = []
      const out = internals.useMemories(...args)
      for (const run of pending) run()
      return out
    },
    unmount() { for (const slot of slots) if (slot && typeof slot.cleanup === 'function') slot.cleanup() },
  }
}

const mem = (id, text, extra = {}) => ({ source: 'memories', id, text, length: Array.from(text).length, cut: false, ...extra })
const FIRST = {
  ok: true,
  memories: [mem('m-1', 'Lives in Hangzhou', { date: '2026-12-01', cues: ['home town'] }), mem('m-2', 'Has a black cat', { cut: true, length: 900 })],
  total: 57, offset: 0,
  stores: [{ source: 'memories', count: 57, listable: true, cues: true }, { source: 'archive', count: 3, listable: true, cues: false }],
}
const SECOND = { ...FIRST, memories: [mem('m-21', 'Drinks oolong')], offset: 20 }
const WHOLE_1 = { source: 'memories', id: 'm-1', text: 'Lives in Hangzhou, near the lake', length: 32, date: '2026-12-01', fields: { kind: 'event' }, cues: ['home town'] }
const WHOLE_2 = { source: 'memories', id: 'm-2', text: 'Has a black cat called Coal, who sleeps on the windowsill', length: 56 }

// A fetch that answers the memories route: `lists`, `gets` and `cues` are lists of answers (or functions) used in turn.
function memoriesFetch({ lists = [], gets = [], cues = [], marks = [] } = {}) {
  const calls = []
  const fetchImpl = (route, init = {}) => {
    const body = JSON.parse(init.body)
    calls.push(body)
    const queue = body.action === 'list' ? lists : body.action === 'get' ? gets : body.action === 'replaced' ? marks : cues
    const next = queue.length > 1 ? queue.shift() : queue[0]
    return Promise.resolve(typeof next === 'function' ? next(body) : next).then((answer) => {
      if (answer instanceof Error) throw answer
      return { ok: true, status: 200, json: async () => answer }
    })
  }
  return { calls, fetchImpl, listed: () => calls.filter((c) => c.action === 'list') }
}

// A host with the list read and, optionally, a memory opened.
async function shown(options = {}) {
  const fake = memoriesFetch({ lists: [FIRST], gets: [{ ok: true, memory: WHOLE_1 }], cues: [{ ok: true, cues: ['home town', 'lake'] }], ...options })
  const host = hookHost()
  host.render(fake.fetchImpl, true, 20)
  await tick()
  return { host, ...fake, now: () => host.render(fake.fetchImpl, true, 20) }
}
const open = async (s, index = 0) => {
  const row = memories.rows(s.now().answer)[index]
  s.now().toggle(row)
  await tick()
  return row
}

test('useMemories(): reads nothing until the tab is shown, then one page, and keeps the answer; showing the tab again does not read again', async () => {
  const fake = memoriesFetch({ lists: [FIRST] })
  const host = hookHost()
  let state = host.render(fake.fetchImpl, false)
  assert.equal(state.phase, 'idle')
  await tick()
  assert.equal(fake.calls.length, 0)
  state = host.render(fake.fetchImpl, true)
  assert.equal(state.phase, 'idle', 'the effect has started the read, the answer is not here yet')
  await tick()
  state = host.render(fake.fetchImpl, true)
  assert.deepEqual(fake.calls, [{ action: 'list', offset: 0, limit: 20 }])
  assert.equal(state.phase, 'done')
  assert.deepEqual(plain(state.answer), FIRST)
  assert.deepEqual([state.code, state.text, state.query, state.source, state.offset, state.open], [null, '', '', null, 0, null])
  host.render(fake.fetchImpl, true)
  await tick()
  host.render(fake.fetchImpl, false)
  host.render(fake.fetchImpl, true)
  await tick()
  assert.equal(fake.calls.length, 1, 'rendering again, or leaving the tab and coming back, does not read again: the list is not polled')
})

test('useMemories(): a reading that is not ok, a refused call and a lost connection are each a failed state with a code and no answer; reload() reads again', async () => {
  for (const [read, code] of [[{ ok: false, code: 'unavailable' }, 'unavailable'], [{ ok: false, code: 'unsupported' }, 'unsupported'], [{ ok: false }, 'failed'], [null, 'failed'], [new TypeError('Failed to fetch'), 'failed']]) {
    const fake = memoriesFetch({ lists: [read, FIRST] })
    const host = hookHost()
    host.render(fake.fetchImpl, true)
    await tick()
    const state = host.render(fake.fetchImpl, true)
    assert.deepEqual([state.phase, state.answer, state.code], ['failed', null, code], String(read && read.code))
    state.reload()
    await tick()
    assert.deepEqual([host.render(fake.fetchImpl, true).phase, fake.calls.length], ['done', 2])
  }
  const refused = hookHost()
  refused.render(async () => ({ ok: false, status: 403 }), true)
  await tick()
  assert.equal(refused.render(async () => ({ ok: false, status: 403 }), true).code, 'failed')
})

test('useMemories(): a search reads from the start with the trimmed text; a text that cannot be searched does nothing; clear() reads everything again', async () => {
  const s = await shown({ lists: [FIRST, SECOND, FIRST] })
  s.now().setText('  杭州 ')
  assert.equal(s.now().text, '  杭州 ', 'the box keeps what was typed')
  s.now().goTo(20)
  await tick()
  assert.deepEqual(s.listed()[1], { action: 'list', offset: 20, limit: 20 })
  assert.equal(await s.now().search(), true)
  assert.deepEqual(s.listed()[2], { action: 'list', query: '杭州', offset: 0, limit: 20 })
  assert.deepEqual([s.now().query, s.now().offset], ['杭州', 0])
  s.now().setText('   ')
  assert.equal(await s.now().search(), false)
  assert.equal(s.listed().length, 3, 'nothing was asked')
  s.now().clear()
  await tick()
  assert.deepEqual(s.listed()[3], { action: 'list', offset: 0, limit: 20 })
  assert.deepEqual([s.now().query, s.now().text], ['', ''])
})

test('useMemories(): a store choice and a page change keep the search; a new search or store starts at the first page', async () => {
  const s = await shown({ lists: [FIRST] })
  s.now().setText('tea')
  await s.now().search()
  await s.now().goTo(20)
  assert.deepEqual(s.listed().at(-1), { action: 'list', query: 'tea', offset: 20, limit: 20 })
  s.now().setSource('archive')
  await tick()
  assert.deepEqual(s.listed().at(-1), { action: 'list', query: 'tea', source: 'archive', offset: 0, limit: 20 })
  assert.deepEqual([s.now().source, s.now().offset], ['archive', 0])
  await s.now().goTo(40)
  assert.deepEqual(s.listed().at(-1), { action: 'list', query: 'tea', source: 'archive', offset: 40, limit: 20 })
  s.now().setSource(null)
  await tick()
  assert.deepEqual(s.listed().at(-1), { action: 'list', query: 'tea', offset: 0, limit: 20 }, 'all stores: no source key')
  for (const bad of [-1, 1.5, '20', null, NaN]) {
    const before = s.listed().length
    s.now().goTo(bad)
    await tick()
    assert.equal(s.listed().length, before, String(bad))
  }
})

test('useMemories(): the old list stays on screen while the next page is read, and an older answer never replaces a newer one', async () => {
  let release
  const slow = () => new Promise((resolve) => { release = () => resolve(FIRST) })
  const fake = memoriesFetch({ lists: [slow, SECOND] })
  const host = hookHost()
  host.render(fake.fetchImpl, true)
  await tick()
  host.render(fake.fetchImpl, true).goTo(20) // a newer read, answered at once
  const during = host.render(fake.fetchImpl, true)
  assert.equal(during.phase, 'loading')
  await tick()
  release() // the older read arrives late
  await tick()
  const state = host.render(fake.fetchImpl, true)
  assert.equal(state.phase, 'done')
  assert.deepEqual(plain(state.answer), SECOND)
  const keep = await shown({ lists: [FIRST, () => new Promise(() => {})] })
  keep.now().goTo(20)
  const waiting = keep.now()
  assert.deepEqual([waiting.phase, plain(waiting.answer)], ['loading', FIRST], 'the page is there, only its buttons are off')
})

test('useMemories(): pressing a memory reads it whole; pressing it again closes it; another one takes its place', async () => {
  const s = await shown({ gets: [{ ok: true, memory: WHOLE_1 }, { ok: true, memory: WHOLE_2 }] })
  const [one, two] = memories.rows(s.now().answer)
  s.now().toggle(one)
  const loading = s.now()
  assert.deepEqual(plain([loading.open, loading.detail.phase, loading.detail.memory]), [{ key: one.key, source: 'memories', id: 'm-1' }, 'loading', null])
  assert.deepEqual(plain(loading.edit), { cues: ['home town'], input: '' }, 'the list’s own cues until the memory is read')
  await tick()
  const reading = s.now()
  assert.deepEqual(s.calls.filter((c) => c.action === 'get'), [{ action: 'get', source: 'memories', id: 'm-1' }])
  assert.deepEqual([reading.detail.phase, reading.detail.code], ['done', null])
  assert.deepEqual(plain(reading.detail.memory), WHOLE_1)
  s.now().toggle(two)
  await tick()
  const second = s.now()
  assert.equal(second.open.key, two.key, 'one open at a time')
  assert.deepEqual(plain(second.detail.memory), WHOLE_2)
  assert.deepEqual(plain(second.edit), { cues: [], input: '' })
  s.now().toggle(two)
  const closed = s.now()
  assert.deepEqual(plain([closed.open, closed.detail, closed.edit, closed.save]), [null, { phase: 'idle', memory: null, code: null }, { cues: [], input: '' }, { phase: 'idle', code: null }])
  assert.equal(s.calls.filter((c) => c.action === 'get').length, 2, 'closing reads nothing')
  assert.equal(s.listed().length, 1, 'opening and closing do not read the list')
})

test('useMemories(): an answer for a memory that was closed or replaced meanwhile is dropped', async () => {
  let release
  const slow = () => new Promise((resolve) => { release = () => resolve({ ok: true, memory: WHOLE_1 }) })
  const s = await shown({ gets: [slow, { ok: true, memory: WHOLE_2 }] })
  const [one, two] = memories.rows(s.now().answer)
  s.now().toggle(one)
  s.now().toggle(two)
  await tick()
  release()
  await tick()
  const state = s.now()
  assert.equal(state.open.key, two.key)
  assert.deepEqual(plain(state.detail.memory), WHOLE_2)
})

test('useMemories(): a memory that cannot be read says why (unknown, failed, a lost connection) and offers no cue editor state', async () => {
  for (const [get, code] of [[{ ok: false, code: 'unknown' }, 'unknown'], [{ ok: false, code: 'unsupported' }, 'unsupported'], [{ ok: false }, 'failed'], [null, 'failed'], [new TypeError('Failed to fetch'), 'failed']]) {
    const s = await shown({ gets: [get] })
    await open(s)
    const state = s.now()
    assert.deepEqual([state.detail.phase, state.detail.code, state.detail.memory], ['failed', code, null], String(get && get.code))
    assert.ok(state.open, 'it stays open, showing the cut text and the reason')
  }
})

test('useMemories(): a new read of the list closes the open memory', async () => {
  const s = await shown({ lists: [FIRST, SECOND] })
  await open(s)
  assert.ok(s.now().open)
  s.now().goTo(20)
  const state = s.now()
  assert.deepEqual(plain([state.open, state.detail.phase, state.edit]), [null, 'idle', { cues: [], input: '' }])
})

test('the cue draft: starts as the stored cues, adds without repeating, removes by position, reverts, and every edit clears the line of the last save', async () => {
  const s = await shown()
  await open(s)
  assert.deepEqual(plain(s.now().edit), { cues: ['home town'], input: '' })
  s.now().setInput('lake')
  assert.deepEqual(plain(s.now().edit), { cues: ['home town'], input: 'lake' })
  assert.equal(s.now().add(), true)
  assert.deepEqual(plain(s.now().edit), { cues: ['home town', 'lake'], input: '' })
  s.now().setInput('lake')
  assert.equal(s.now().add(), false, 'not twice')
  assert.deepEqual(plain(s.now().edit), { cues: ['home town', 'lake'], input: '' })
  s.now().setInput('   ')
  assert.equal(s.now().add(), false)
  s.now().remove(0)
  assert.deepEqual(plain(s.now().edit.cues), ['lake'])
  s.now().remove(7)
  assert.deepEqual(plain(s.now().edit.cues), ['lake'])
  s.now().setInput('typed but not added')
  s.now().revert()
  assert.deepEqual(plain(s.now().edit), { cues: ['home town'], input: '' }, 'back to what is stored')
  for (const text of ['a', 'b', 'c', 'd', 'e']) { s.now().setInput(text); s.now().add() }
  assert.equal(s.now().edit.cues.length, 6)
  s.now().setInput('g')
  assert.equal(s.now().add(), false, 'six at most')
  assert.deepEqual([s.now().edit.cues.length, s.now().edit.input], [6, 'g'])
})

test('saveCues(): one POST with the draft; the row, the open memory and the draft show what is stored, "saved" shows and goes away by itself', async () => {
  const s = await shown({ cues: [{ ok: true, cues: ['home town', 'lake'] }] })
  const row = await open(s)
  assert.equal(await s.now().saveCues(), false, 'nothing changed: nothing is sent')
  assert.equal(s.calls.filter((c) => c.action === 'cues').length, 0)
  s.now().setInput('lake')
  s.now().add()
  const done = s.now().saveCues()
  assert.deepEqual(plain(s.now().save), { phase: 'saving', code: null })
  assert.equal(await s.now().saveCues(), false, 'a second press while one is on its way does nothing')
  assert.equal(await done, true)
  assert.deepEqual(s.calls.filter((c) => c.action === 'cues'), [{ action: 'cues', source: 'memories', id: 'm-1', cues: ['home town', 'lake'] }])
  const after = s.now()
  assert.deepEqual(plain(after.save), { phase: 'saved', code: null })
  assert.deepEqual(plain(after.detail.memory.cues), ['home town', 'lake'])
  assert.deepEqual(plain(after.edit), { cues: ['home town', 'lake'], input: '' })
  assert.deepEqual(plain(memories.rows(after.answer).find((r) => r.key === row.key).cues), ['home town', 'lake'], 'the row shows the stored cues')
  assert.equal(memories.canSave(memories.storedCues(after.detail.memory), after.edit.cues), false, 'save is off again')
  assert.equal(s.listed().length, 1, 'a save does not read the list again')
  await new Promise((resolve) => setTimeout(resolve, 60))
  assert.deepEqual(plain(s.now().save), { phase: 'idle', code: null }, 'the note goes away')
})

test('saveCues(): removing every cue sends the empty list, and the row has none afterwards', async () => {
  const s = await shown({ cues: [{ ok: true, cues: [] }] })
  const row = await open(s)
  s.now().remove(0)
  assert.equal(await s.now().saveCues(), true)
  assert.deepEqual(s.calls.filter((c) => c.action === 'cues')[0].cues, [])
  const after = s.now()
  assert.deepEqual(plain(after.edit.cues), [])
  const stored = memories.rows(after.answer).find((r) => r.key === row.key)
  assert.deepEqual([stored.cues, stored.cueCount], [[], 0])
  assert.deepEqual(plain(after.detail.memory.cues ?? []), [])
})

test('saveCues(): a refused save keeps what was typed and says why under the editor; the next try clears that', async () => {
  const s = await shown({ cues: [{ ok: false, code: 'unknown' }, { ok: false, code: 'cannot' }, { ok: false }, new TypeError('Failed to fetch'), { ok: true, cues: ['home town', 'lake'] }] })
  await open(s)
  s.now().setInput('lake')
  s.now().add()
  const codes = []
  for (let i = 0; i < 4; i += 1) {
    assert.equal(await s.now().saveCues(), false)
    const state = s.now()
    codes.push(state.save.code)
    assert.equal(state.save.phase, 'failed')
    assert.deepEqual(plain(state.edit), { cues: ['home town', 'lake'], input: '' }, 'what the person typed is still there')
    assert.deepEqual(plain(state.detail.memory.cues), ['home town'], 'the stored cues did not change')
  }
  assert.deepEqual(codes, ['unknown', 'cannot', 'failed', 'failed'])
  s.now().remove(1)
  assert.deepEqual(plain(s.now().save), { phase: 'idle', code: null }, 'an edit clears the line')
  s.now().setInput('lake')
  s.now().add()
  assert.equal(await s.now().saveCues(), true)
})

test('saveCues(): not for a store that keeps no cues, and an answer that arrives for a memory that is no longer open only updates its row', async () => {
  const none = await shown({ lists: [{ ...FIRST, memories: [mem('a-1', 'Archived note', { source: 'archive' })] }], gets: [{ ok: true, memory: { source: 'archive', id: 'a-1', text: 'Archived note', length: 13 } }] })
  await open(none)
  none.now().setInput('x')
  none.now().add()
  assert.equal(await none.now().saveCues(), false)
  assert.equal(none.calls.filter((c) => c.action === 'cues').length, 0, 'the store keeps no cues: nothing is sent')
  let release
  const s = await shown({ gets: [{ ok: true, memory: WHOLE_1 }, { ok: true, memory: WHOLE_2 }], cues: [() => new Promise((resolve) => { release = () => resolve({ ok: true, cues: ['home town', 'lake'] }) })] })
  const [one, two] = memories.rows(s.now().answer)
  await open(s, 0)
  s.now().setInput('lake')
  s.now().add()
  const pending = s.now().saveCues()
  s.now().toggle(two)
  await tick()
  release()
  assert.equal(await pending, true)
  const state = s.now()
  assert.equal(state.open.key, two.key)
  assert.deepEqual(plain(state.edit), { cues: [], input: '' }, 'the other memory’s editor is not touched')
  assert.deepEqual(plain(state.save), { phase: 'idle', code: null })
  assert.deepEqual(plain(memories.rows(state.answer).find((r) => r.key === one.key).cues), ['home town', 'lake'])
})

test('useMemories(): nothing is set after the page is gone', async () => {
  let release
  const fake = memoriesFetch({ lists: [() => new Promise((resolve) => { release = () => resolve(FIRST) })] })
  const host = hookHost()
  host.render(fake.fetchImpl, true)
  await tick()
  host.unmount()
  release()
  await tick()
  assert.equal(host.render(fake.fetchImpl, true).phase, 'loading', 'the late answer was not applied')
})

// ------------------------------------------------------------------ the tab

const IDLE_DETAIL = { phase: 'idle', memory: null, code: null }
const IDLE_SAVE = { phase: 'idle', code: null }
const ONE_STORE = { ...FIRST, stores: [FIRST.stores[0]] }
const ready = (extra = {}) => ({
  phase: 'done', answer: FIRST, code: null, text: '', query: '', source: null, offset: 0, open: null, detail: IDLE_DETAIL, edit: { cues: [], input: '' }, save: IDLE_SAVE, ...extra,
})
const failedState = (code) => ({ ...ready({ phase: 'failed', answer: null, code }) })
// The row at `index` of FIRST as an open memory whose whole text was read (or not yet).
const openAt = (index, { memory, detail, edit, save, mark, answer = FIRST } = {}) => {
  const row = memories.rows(answer)[index]
  const got = memory === undefined ? [WHOLE_1, WHOLE_2][index] : memory
  return ready({
    answer,
    open: { key: row.key, source: row.source, id: row.id },
    detail: detail || (got ? { phase: 'done', memory: got, code: null } : IDLE_DETAIL),
    edit: edit || { cues: memories.storedCues(got), input: '' },
    save: save || IDLE_SAVE,
    ...(mark ? { mark } : {}),
  })
}
// Every call the tab makes is recorded; search is answered with a promise, as the hook does.
function handedState(state) {
  const calls = []
  const rec = (name, result) => (...args) => { calls.push([name, ...args]); return result }
  return {
    ...state,
    calls,
    setText: rec('setText'), search: rec('search', Promise.resolve(true)), clear: rec('clear', Promise.resolve()), setSource: rec('setSource', Promise.resolve()),
    goTo: rec('goTo', Promise.resolve()), reload: rec('reload', Promise.resolve()), toggle: rec('toggle'), setInput: rec('setInput', true), add: rec('add', true),
    remove: rec('remove', true), revert: rec('revert', true), saveCues: rec('saveCues', Promise.resolve(true)), unmark: rec('unmark', Promise.resolve(true)),
  }
}
const coreDone = (extra = {}) => ({
  phase: 'done', answer: { ok: true, day: '2026-11-28', core: [{ source: 'memories', id: 'm-2', text: 'Has a black cat', how: 'added' }], leftOut: [], removed: [], characters: 15, budget: 800, rule: 'none' }, code: null, busy: {}, errors: {}, ...extra,
})
function coreHanded(state) {
  const calls = []
  return { ...state, calls, reload: () => { calls.push('reload') }, mark: (key, body) => { calls.push({ key, body }); return Promise.resolve(true) } }
}

function renderTab({ lang = 'en', state = ready(), core } = {}) {
  const t = translatorFor(lang, shared)
  const handed = handedState(state)
  const coreState = core ? coreHanded(core) : undefined
  return { tree: expand(shared.internals.MemoriesTab({ t, memories: handed, core: coreState })), t, calls: handed.calls, coreCalls: coreState && coreState.calls }
}
const buttonsOf = (tree) => findAll(tree, (n) => n.type === 'button')
const labelled = (tree, text) => buttonsOf(tree).filter((button) => textOf(button) === text)
const memRows = (tree) => withClass(tree, 'fmg-mem')

test('MemoriesTab: before the first answer it says it is reading, and draws no search and no list', () => {
  for (const lang of LANGS) {
    for (const state of [ready({ phase: 'idle', answer: null }), ready({ phase: 'loading', answer: null })]) {
      const { tree, t } = renderTab({ lang, state })
      assert.equal(textOf(withRole(tree, 'status')[0]), t('memories.loading'))
      assert.equal(buttonsOf(tree).length, 0)
      assert.equal(memRows(tree).length, 0)
      assert.equal(findAll(tree, (n) => n.type === 'input').length, 0)
    }
  }
})

test('MemoriesTab: unavailable, unsupported and failed each say their own thing; the ones that can pass have the retry button; a failure is an alert', () => {
  for (const lang of LANGS) {
    for (const [code, retry, alert] of [['unavailable', true, 0], ['unsupported', false, 0], ['failed', true, 1], ['something-new', true, 1]]) {
      const { tree, t, calls } = renderTab({ lang, state: failedState(code) })
      const key = ['unavailable', 'unsupported'].includes(code) ? 'memories.' + code : 'memories.failed'
      assert.ok(textOf(tree).includes(t(key)), `${lang} ${code}`)
      assert.notEqual(t(key), key)
      const buttons = buttonsOf(tree)
      assert.equal(buttons.length, retry ? 1 : 0, `${lang} ${code}`)
      if (retry) {
        assert.equal(textOf(buttons[0]), t('memories.retry'))
        buttons[0].props.onClick()
        assert.deepEqual(calls, [['reload']])
      }
      assert.equal(withRole(tree, 'alert').length, alert, `${lang} ${code}`)
      assert.equal(memRows(tree).length, 0)
      assert.equal(findAll(tree, (n) => n.type === 'input').length, 0, 'no search while there is nothing to search')
    }
  }
  assert.equal(renderTab({ lang: 'zh', state: failedState('unsupported') }).t('memories.unsupported'), '这个网关不让这个页面查看记忆。用自己的网关时，要在它的配置里给这个客户端加上 manage = true。')
  assert.ok(renderTab({ state: failedState('unsupported') }).t('memories.unsupported').includes('manage = true'))
})

test('MemoriesTab: a good answer has the title, the summary, the search, one row for each memory and the pager', () => {
  for (const lang of LANGS) {
    const { tree, t } = renderTab({ lang, state: ready({ offset: 0 }) })
    assert.equal(tree.type, 'section')
    assert.equal(tree.props['aria-label'], t('memories.title'))
    assert.deepEqual(withClass(tree, 'fmg-section__title').map(textOf), [t('memories.title')])
    assert.ok(textOf(tree).includes(t('memories.intro')))
    assert.ok(textOf(tree).includes(t('memories.total', { count: 57 })))
    const rows = memRows(tree)
    assert.equal(rows.length, 2)
    assert.deepEqual(rows.map((row) => textOf(withClass(row, 'fmg-core__text')[0])), ['Lives in Hangzhou', 'Has a black cat…'], 'an ellipsis only for the cut one')
    assert.ok(textOf(withClass(rows[0], 'fmg-core__facts')[0]).includes('2026-12-01'))
    assert.ok(withClass(tree, 'fmg-group').length >= 1)
    assert.equal(findAll(tree, (n) => n.type === 'ul')[0].props.className, 'fmg-rows')
    assert.ok(textOf(tree).includes(t('memories.range', { from: 1, to: 2, total: 57 })))
    assert.ok(!/undefined|\[object Object\]|NaN|null|\{\w+\}/.test(textOf(tree)), textOf(tree))
  }
  const zh = renderTab({ lang: 'zh', state: ready() })
  assert.ok(textOf(zh.tree).includes('共 57 条'))
  assert.ok(textOf(zh.tree).includes('第 1 到 2 条，共 57 条'))
  const one = renderTab({ state: ready({ answer: { ...FIRST, total: 1 } }) })
  assert.ok(textOf(one.tree).includes(one.t('memories.totalOne', { count: 1 })))
  assert.equal(one.t('memories.totalOne', { count: 1 }), '1 memory in all')
})

test('MemoriesTab: a row has a tag with the number of its cues only when it has some, and the store’s name only when there are several stores', () => {
  for (const lang of LANGS) {
    const several = renderTab({ lang, state: ready() })
    const rows = memRows(several.tree)
    assert.deepEqual(rows.map((row) => withClass(row, 'fmg-tag').map(textOf)), [[several.t('memories.cueCountOne', { count: 1 }), 'memories'], ['memories']])
    const single = renderTab({ lang, state: ready({ answer: ONE_STORE }) })
    assert.deepEqual(memRows(single.tree).map((row) => withClass(row, 'fmg-tag').map(textOf)), [[single.t('memories.cueCountOne', { count: 1 })], []])
    const three = renderTab({ lang, state: ready({ answer: { ...ONE_STORE, memories: [mem('m-9', 'Three cues', { cues: ['a', 'b', 'c'] })] } }) })
    assert.deepEqual(withClass(memRows(three.tree)[0], 'fmg-tag').map(textOf), [three.t('memories.cueCount', { count: 3 })])
  }
  const en = renderTab({ state: ready({ answer: { ...ONE_STORE, memories: [mem('m-9', 'Three cues', { cues: ['a', 'b', 'c'] })] } }) })
  assert.deepEqual(withClass(memRows(en.tree)[0], 'fmg-tag').map(textOf), ['3 cues'])
  const zh = renderTab({ lang: 'zh', state: ready({ answer: { ...ONE_STORE, memories: [mem('m-9', 'Three cues', { cues: ['a', 'b', 'c'] })] } }) })
  assert.deepEqual(withClass(memRows(zh.tree)[0], 'fmg-tag').map(textOf), ['3 条线索'])
})

test('MemoriesTab: the choice of a store is there only with several stores, lists them with their counts, and sends the choice (all stores is none)', () => {
  const single = renderTab({ state: ready({ answer: ONE_STORE }) })
  assert.equal(findAll(single.tree, (n) => n.type === 'select').length, 0)
  for (const lang of LANGS) {
    const { tree, t, calls } = renderTab({ lang, state: ready({ source: 'archive' }) })
    const [select] = findAll(tree, (n) => n.type === 'select')
    assert.equal(select.props.id, 'feiyu-memgate-memories-store')
    assert.equal(select.props['aria-label'], t('memories.storeLabel'))
    assert.equal(select.props.value, 'archive')
    assert.deepEqual(findAll(select, (n) => n.type === 'option').map((o) => [o.props.value, textOf(o)]), [['', t('memories.allStores')], ['memories', 'memories · 57'], ['archive', 'archive · 3']])
    select.props.onChange({ target: { value: 'memories' } })
    select.props.onChange({ target: { value: '' } })
    assert.deepEqual(calls, [['setSource', 'memories'], ['setSource', '']])
  }
  assert.equal(renderTab({ state: ready() }).tree && findAll(renderTab({ state: ready() }).tree, (n) => n.type === 'select')[0].props.value, '', 'no store chosen is the empty value')
  assert.equal(findAll(renderTab({ state: ready({ phase: 'loading' }) }).tree, (n) => n.type === 'select')[0].props.disabled, true, 'off while loading')
})

test('MemoriesTab: the search has a field and a button that do the same on Enter, a clear control only while a search is on, and is off while loading or without a text', () => {
  for (const lang of LANGS) {
    const idle = renderTab({ lang, state: ready() })
    const [input] = findAll(idle.tree, (n) => n.type === 'input')
    assert.equal(input.props.id, 'feiyu-memgate-memories-search')
    assert.equal(input.props.maxLength, 200)
    assert.equal(input.props['aria-label'], idle.t('memories.searchLabel'))
    assert.equal(input.props.placeholder, idle.t('memories.searchPlaceholder'))
    input.props.onChange({ target: { value: 'tea' } })
    assert.deepEqual(idle.calls, [['setText', 'tea']])
    assert.deepEqual(labelled(idle.tree, idle.t('memories.clear')), [], 'nothing to clear')
    assert.equal(labelled(idle.tree, idle.t('memories.search'))[0].props.disabled, true, 'no text, no search')
    const typed = renderTab({ lang, state: ready({ text: '  tea ' }) })
    const [button] = labelled(typed.tree, typed.t('memories.search'))
    assert.equal(button.props.disabled, undefined)
    button.props.onClick()
    const [form] = findAll(typed.tree, (n) => n.type === 'form' && n.props.className === 'fmg-mem__search')
    const event = { preventDefault() { event.prevented = true } }
    form.props.onSubmit(event)
    assert.equal(event.prevented, true)
    assert.deepEqual(typed.calls, [['search'], ['search']], 'the button and Enter do the same')
    const searching = renderTab({ lang, state: ready({ text: 'tea', query: 'tea' }) })
    const [clear] = labelled(searching.tree, searching.t('memories.clear'))
    clear.props.onClick()
    assert.deepEqual(searching.calls, [['clear']])
    assert.ok(textOf(searching.tree).includes(searching.t('memories.found', { count: 57 })), 'the summary says what a search found')
    const loading = renderTab({ lang, state: ready({ text: 'tea', phase: 'loading' }) })
    assert.equal(labelled(loading.tree, loading.t('memories.search'))[0].props.disabled, true)
    findAll(loading.tree, (n) => n.type === 'form')[0].props.onSubmit({ preventDefault() {} })
    assert.deepEqual(loading.calls, [], 'Enter while a page is being read does nothing')
    const blocked = renderTab({ lang, state: ready({ text: '   ' }) })
    findAll(blocked.tree, (n) => n.type === 'form')[0].props.onSubmit({ preventDefault() {} })
    assert.deepEqual(blocked.calls, [], 'Enter with nothing to search for does nothing')
  }
  assert.equal(renderTab({ lang: 'zh' }).t('memories.search'), '搜索')
  assert.equal(renderTab({ lang: 'zh' }).t('memories.clear'), '清除')
})

test('MemoriesTab: an empty store and a search with no match say different things, and a search that matched nothing keeps the search and the clear control', () => {
  const none = { ...ONE_STORE, memories: [], total: 0 }
  for (const lang of LANGS) {
    const empty = renderTab({ lang, state: ready({ answer: none }) })
    assert.equal(textOf(withRole(empty.tree, 'status').find((n) => textOf(n) === empty.t('memories.empty'))), empty.t('memories.empty'))
    assert.equal(memRows(empty.tree).length, 0)
    assert.deepEqual(labelled(empty.tree, empty.t('memories.prev')), [], 'no pager for nothing')
    const found = renderTab({ lang, state: ready({ answer: none, text: 'zzz', query: 'zzz' }) })
    assert.ok(withRole(found.tree, 'status').some((n) => textOf(n) === found.t('memories.noMatch')))
    assert.equal(labelled(found.tree, found.t('memories.clear')).length, 1)
    assert.equal(findAll(found.tree, (n) => n.type === 'input').length, 1)
  }
  assert.equal(renderTab({ lang: 'zh' }).t('memories.empty'), '这里还没有记忆。')
  assert.equal(renderTab({ lang: 'zh' }).t('memories.noMatch'), '没有找到。')
})

test('MemoriesTab: the pager says which are shown, goes to the page before and after, and is off at the ends and while loading', () => {
  for (const lang of LANGS) {
    const middle = renderTab({ lang, state: ready({ answer: { ...FIRST, offset: 20 }, offset: 20 }) })
    const [prev] = labelled(middle.tree, middle.t('memories.prev'))
    const [next] = labelled(middle.tree, middle.t('memories.next'))
    assert.deepEqual([prev.props.disabled, next.props.disabled], [undefined, undefined])
    prev.props.onClick()
    next.props.onClick()
    assert.deepEqual(middle.calls, [['goTo', 0], ['goTo', 40]])
    assert.ok(textOf(middle.tree).includes(middle.t('memories.range', { from: 21, to: 22, total: 57 })))
    const first = renderTab({ lang, state: ready() })
    assert.deepEqual([labelled(first.tree, first.t('memories.prev'))[0].props.disabled, labelled(first.tree, first.t('memories.next'))[0].props.disabled], [true, undefined])
    const last = renderTab({ lang, state: ready({ answer: { ...FIRST, offset: 40 }, offset: 40 }) })
    assert.deepEqual([labelled(last.tree, last.t('memories.prev'))[0].props.disabled, labelled(last.tree, last.t('memories.next'))[0].props.disabled], [undefined, true])
    const loading = renderTab({ lang, state: ready({ phase: 'loading', answer: { ...FIRST, offset: 20 }, offset: 20 }) })
    assert.deepEqual([labelled(loading.tree, loading.t('memories.prev'))[0].props.disabled, labelled(loading.tree, loading.t('memories.next'))[0].props.disabled], [true, true])
    assert.equal(memRows(loading.tree).length, 2, 'the page stays while the next one is read')
  }
  assert.equal(renderTab({ lang: 'zh' }).t('memories.prev'), '上一页')
  assert.equal(renderTab({ lang: 'zh' }).t('memories.next'), '下一页')
})

test('MemoriesTab: a row is a button that says whether it is open, points at what it opens and sends its row when pressed; one is open at a time', () => {
  const closed = renderTab({ state: ready() })
  const heads = withClass(closed.tree, 'fmg-mem__head')
  assert.deepEqual(heads.map((head) => [head.type, head.props.type, head.props['aria-expanded'], head.props['aria-controls']]), [['button', 'button', 'false', undefined], ['button', 'button', 'false', undefined]])
  heads[1].props.onClick()
  assert.deepEqual(plain(closed.calls[0][1]), plain(memories.rows(FIRST)[1]), 'the row is handed over whole')
  assert.equal(closed.calls[0][0], 'toggle')
  assert.equal(withClass(closed.tree, 'fmg-mem__detail').length, 0)
  const opened = renderTab({ state: openAt(0) })
  const openHeads = withClass(opened.tree, 'fmg-mem__head')
  assert.deepEqual(openHeads.map((head) => head.props['aria-expanded']), ['true', 'false'])
  const [detail] = withClass(opened.tree, 'fmg-mem__detail')
  assert.equal(openHeads[0].props['aria-controls'], detail.props.id)
  assert.match(detail.props.id, /^feiyu-memgate-memory-/)
  assert.equal(withClass(opened.tree, 'fmg-mem__detail').length, 1)
})

test('MemoriesTab: an open memory shows the cut text while it is read and then the whole text, with its type and event date', () => {
  for (const lang of LANGS) {
    const loading = renderTab({ lang, state: openAt(1, { memory: null, detail: { phase: 'loading', memory: null, code: null } }) })
    assert.equal(textOf(withClass(memRows(loading.tree)[1], 'fmg-core__text')[0]), 'Has a black cat…', 'the cut text stays')
    assert.ok(withRole(loading.tree, 'status').some((n) => textOf(n) === loading.t('memories.detailLoading')))
    assert.equal(withClass(loading.tree, 'fmg-cues').length, 0, 'no editor until the stored cues are known')
    const whole = renderTab({ lang, state: openAt(0) })
    assert.equal(textOf(withClass(memRows(whole.tree)[0], 'fmg-core__text')[0]), 'Lives in Hangzhou, near the lake', 'the whole text, and no ellipsis')
    const [detail] = withClass(whole.tree, 'fmg-mem__detail')
    assert.deepEqual(withClass(detail, 'fmg-core__facts').map(textOf), [whole.t('trial.kind.event')])
    const typed = renderTab({ lang, state: openAt(0, { memory: { ...WHOLE_1, fields: { kind: 'plan', event_date: '2027-01-02' } } }) })
    assert.deepEqual(withClass(withClass(typed.tree, 'fmg-mem__detail')[0], 'fmg-core__facts').map(textOf).join('\n'), [typed.t('trial.kind.plan'), typed.t('trial.field.eventDate', { date: '2027-01-02' })].join('\n'))
    const bare = renderTab({ lang, state: openAt(1) })
    assert.equal(withClass(withClass(bare.tree, 'fmg-mem__detail')[0], 'fmg-core__facts').length, 0, 'nothing to say about a memory without a type or an event date')
  }
})

test('MemoriesTab: an open memory that could not be read says why under it, as an alert, and keeps the cut text', () => {
  for (const lang of LANGS) {
    for (const [code, key] of [['unknown', 'memories.detailUnknown'], ['failed', 'memories.detailFailed'], ['unsupported', 'memories.detailFailed']]) {
      const { tree, t } = renderTab({ lang, state: openAt(1, { memory: null, detail: { phase: 'failed', memory: null, code } }) })
      const [detail] = withClass(tree, 'fmg-mem__detail')
      assert.deepEqual(withRole(detail, 'alert').map(textOf), [t(key)], `${lang} ${code}`)
      assert.equal(textOf(withClass(memRows(tree)[1], 'fmg-core__text')[0]), 'Has a black cat…')
      assert.equal(withClass(tree, 'fmg-cues').length, 0)
    }
  }
  assert.equal(renderTab({ lang: 'zh' }).t('memories.detailUnknown'), '这条记忆已经不在了。')
})

test('the cue editor: a sentence about what cues are for, the cues as chips that can be removed, an input to add one and Save and Revert', () => {
  for (const lang of LANGS) {
    const { tree, t, calls } = renderTab({ lang, state: openAt(0, { edit: { cues: ['home town', 'West Lake'], input: 'lak' } }) })
    const [editor] = withClass(tree, 'fmg-cues')
    assert.ok(textOf(editor).includes(t('memories.cues.about')))
    assert.deepEqual(withClass(editor, 'fmg-chip').map((chip) => textOf(withClass(chip, 'fmg-chip__text')[0])), ['home town', 'West Lake'])
    const removes = withClass(editor, 'fmg-chip__remove')
    assert.deepEqual(removes.map((b) => [b.type, b.props['aria-label']]), [['button', t('memories.cues.remove', { cue: 'home town' })], ['button', t('memories.cues.remove', { cue: 'West Lake' })]])
    removes[1].props.onClick()
    assert.deepEqual(calls, [['remove', 1]])
    const [input] = findAll(editor, (n) => n.type === 'input')
    assert.equal(input.props.id, 'feiyu-memgate-memories-cue')
    assert.equal(input.props.maxLength, 60)
    assert.equal(input.props.value, 'lak')
    assert.equal(input.props['aria-label'], t('memories.cues.addLabel'))
    input.props.onChange({ target: { value: 'lake' } })
    const [form] = findAll(editor, (n) => n.type === 'form')
    const event = { preventDefault() { event.prevented = true } }
    form.props.onSubmit(event)
    labelled(editor, t('memories.cues.add'))[0].props.onClick()
    assert.equal(event.prevented, true)
    assert.deepEqual(calls.slice(1), [['setInput', 'lake'], ['add'], ['add']], 'Enter and the button add')
    assert.equal(labelled(editor, t('memories.cues.add'))[0].props.disabled, undefined)
    const [save] = labelled(editor, t('memories.cues.save'))
    const [revert] = labelled(editor, t('memories.cues.revert'))
    assert.deepEqual([save.props.disabled, revert.props.disabled], [undefined, undefined], 'the list differs from what is stored')
    save.props.onClick()
    revert.props.onClick()
    assert.deepEqual(calls.slice(-2), [['saveCues'], ['revert']])
    assert.equal(save.props.className.includes('fmg-button--primary'), true)
  }
  assert.equal(renderTab({ lang: 'zh' }).t('memories.cues.save'), '保存')
  assert.equal(renderTab({ lang: 'zh' }).t('memories.cues.revert'), '还原')
  assert.equal(renderTab({ lang: 'zh' }).t('memories.cues.saved'), '已保存')
})

test('the cue editor: Save and Revert are off while the list is what is stored, Add is off for a text that cannot be added, and a list of six says so', () => {
  const t = translatorFor('en', shared)
  const same = renderTab({ state: openAt(0) })
  assert.deepEqual([labelled(same.tree, t('memories.cues.save'))[0].props.disabled, labelled(same.tree, t('memories.cues.revert'))[0].props.disabled], [true, true])
  assert.equal(labelled(same.tree, t('memories.cues.add'))[0].props.disabled, true, 'nothing typed')
  assert.equal(withClass(same.tree, 'fmg-chip').length, 1)
  const empty = renderTab({ state: openAt(1) })
  assert.equal(withClass(empty.tree, 'fmg-chip').length, 0)
  assert.ok(textOf(empty.tree).includes(t('memories.cues.none')))
  const six = ['a', 'b', 'c', 'd', 'e', 'f']
  const full = renderTab({ state: openAt(1, { edit: { cues: six, input: 'g' } }) })
  assert.equal(labelled(full.tree, t('memories.cues.add'))[0].props.disabled, true)
  assert.ok(textOf(full.tree).includes(t('memories.cues.full', { max: 6 })))
  assert.equal(t('memories.cues.full', { max: 6 }), 'A memory can have 6 cues at most.')
  const some = renderTab({ state: openAt(1, { edit: { cues: ['a'], input: 'b' } }) })
  assert.equal(labelled(some.tree, t('memories.cues.add'))[0].props.disabled, undefined)
  assert.ok(!textOf(some.tree).includes(t('memories.cues.full', { max: 6 })))
})

test('the cue editor: while a save is on its way every control of it is off; after it a brief "saved" shows; a failed save says why on one line and keeps the chips', () => {
  for (const lang of LANGS) {
    const saving = renderTab({ lang, state: openAt(0, { edit: { cues: ['home town', 'lake'], input: 'x' }, save: { phase: 'saving', code: null } }) })
    const [editor] = withClass(saving.tree, 'fmg-cues')
    assert.deepEqual(buttonsOf(editor).map((b) => b.props.disabled), [true, true, true, true, true], 'two chips, add, save, revert')
    assert.ok(labelled(editor, saving.t('memories.cues.saving')).length === 1, 'the save button says it is saving')
    assert.equal(findAll(editor, (n) => n.type === 'input')[0].props.disabled, true)
    const saved = renderTab({ lang, state: openAt(0, { save: { phase: 'saved', code: null } }) })
    assert.deepEqual(withRole(withClass(saved.tree, 'fmg-cues')[0], 'status').map(textOf), [saved.t('memories.cues.saved')])
    assert.equal(withRole(saved.tree, 'alert').length, 0)
    for (const [code, key] of [['unknown', 'memories.cues.unknown'], ['cannot', 'memories.cues.cannot'], ['failed', 'memories.cues.failed'], ['something-new', 'memories.cues.failed']]) {
      const failed = renderTab({ lang, state: openAt(0, { edit: { cues: ['home town', 'lake'], input: '' }, save: { phase: 'failed', code } }) })
      const [box] = withClass(failed.tree, 'fmg-cues')
      assert.deepEqual(withRole(box, 'alert').map(textOf), [failed.t(key)], `${lang} ${code}`)
      assert.equal(withClass(box, 'fmg-chip').length, 2, 'what the person typed stays')
      assert.equal(labelled(box, failed.t('memories.cues.save'))[0].props.disabled, undefined, 'and can be tried again')
    }
  }
  assert.equal(renderTab({ lang: 'zh' }).t('memories.cues.unknown'), '这条记忆已经不在了。')
})

test('the cue editor: a store that keeps no cues gets one sentence and no editor', () => {
  const none = { ...FIRST, memories: [mem('a-1', 'Archived note', { source: 'archive' })], stores: FIRST.stores }
  const state = openAt(0, { answer: none, memory: { source: 'archive', id: 'a-1', text: 'Archived note, whole', length: 20 } })
  for (const lang of LANGS) {
    const { tree, t } = renderTab({ lang, state })
    const [detail] = withClass(tree, 'fmg-mem__detail')
    assert.ok(textOf(detail).includes(t('memories.cues.notKept')))
    assert.equal(withClass(tree, 'fmg-cues').length, 0)
    assert.equal(withClass(tree, 'fmg-chip').length, 0)
    assert.equal(findAll(detail, (n) => n.type === 'input').length, 0)
    assert.deepEqual(labelled(detail, t('memories.cues.save')), [])
  }
})

test('add to core memory: a button on an open memory that is not in the core, a tag for one that is, and nothing without a good core answer', () => {
  for (const lang of LANGS) {
    const first = renderTab({ lang, state: openAt(0), core: coreDone() })
    const [detail] = withClass(first.tree, 'fmg-mem__detail')
    const add = labelled(detail, first.t('core.add'))
    assert.equal(add.length, 1)
    add[0].props.onClick()
    assert.deepEqual(plain(first.coreCalls), [{ key: core.keyOf('memories', 'm-1'), body: { source: 'memories', id: 'm-1', mark: 'add' } }])
    assert.deepEqual(withClass(detail, 'fmg-tag').map(textOf).filter((x) => x === first.t('core.inCore')), [])
    const second = renderTab({ lang, state: openAt(1), core: coreDone() })
    const [held] = withClass(second.tree, 'fmg-mem__detail')
    assert.deepEqual(labelled(held, second.t('core.add')), [])
    assert.deepEqual(withClass(held, 'fmg-tag').map(textOf), [second.t('core.inCore')], 'already there')
    assert.equal(withClass(memRows(second.tree)[0], 'fmg-mem__detail').length, 0)
    for (const state of [
      { phase: 'failed', answer: null, code: 'off', busy: {}, errors: {} }, { phase: 'failed', answer: null, code: 'unsupported', busy: {}, errors: {} }, { phase: 'failed', answer: null, code: 'failed', busy: {}, errors: {} },
      { phase: 'loading', answer: null, code: null, busy: {}, errors: {} }, { phase: 'idle', answer: null, code: null, busy: {}, errors: {} },
    ]) {
      const none = renderTab({ lang, state: openAt(0), core: state })
      assert.deepEqual(labelled(withClass(none.tree, 'fmg-mem__detail')[0], none.t('core.add')), [], state.phase + ' ' + state.code)
      assert.ok(!textOf(none.tree).includes(none.t('core.inCore')))
    }
  }
  const bare = renderTab({ state: openAt(0) })
  assert.deepEqual(labelled(bare.tree, bare.t('core.add')), [], 'no core state at all')
})

test('add to core memory: off while that memory’s request is on its way, and the line of a failed add shows under it', () => {
  const key = core.keyOf('memories', 'm-1')
  const busy = renderTab({ state: openAt(0), core: coreDone({ busy: { [key]: true } }) })
  assert.equal(labelled(busy.tree, busy.t('core.add'))[0].props.disabled, true)
  for (const lang of LANGS) {
    const { tree, t } = renderTab({ lang, state: openAt(0), core: coreDone({ errors: { [key]: 'unknown' } }) })
    assert.deepEqual(withRole(withClass(tree, 'fmg-mem__detail')[0], 'alert').map(textOf), [t('core.rowUnknown')])
    const failed = renderTab({ lang, state: openAt(0), core: coreDone({ errors: { [key]: 'failed' } }) })
    assert.deepEqual(withRole(withClass(failed.tree, 'fmg-mem__detail')[0], 'alert').map(textOf), [failed.t('core.rowFailed')])
  }
})

test('the texts: both languages say the same thing with the same placeholders, and every key a module asks for is there', () => {
  const dict = plain(shared.internals.dictionaries())
  const keys = Object.keys(dict.en).filter((key) => key.startsWith('memories.'))
  assert.ok(keys.length >= 40, String(keys.length))
  assert.deepEqual(Object.keys(dict.zh).filter((key) => key.startsWith('memories.')).sort(), keys.slice().sort())
  for (const key of keys) {
    assert.deepEqual([...dict.zh[key].matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort(), [...dict.en[key].matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort(), `${key}: placeholders`)
    for (const lang of LANGS) assert.ok(!/—|–/.test(dict[lang][key]), `${lang} ${key}: no dash in running text`)
  }
  assert.deepEqual([dict.en['tab.memories'], dict.zh['tab.memories']], ['Memories', '记忆'])
  const zh = dict.zh
  assert.equal(zh['memories.total'], '共 {count} 条')
  assert.equal(zh['memories.found'], '找到 {count} 条')
  assert.equal(zh['memories.range'], '第 {from} 到 {to} 条，共 {total} 条')
  assert.equal(zh['memories.cueCount'], '{count} 条线索')
  assert.equal(dict.en['memories.cueCount'], '{count} cues')
  assert.equal(zh['memories.retry'], '再试一次')
  // No jargon in what the person reads: the gateway’s own words appear only in the sentence about configuring it.
  for (const lang of LANGS) {
    for (const key of keys.filter((k) => k !== 'memories.unsupported')) assert.ok(!/manage|route|endpoint|\bAPI\b/i.test(dict[lang][key]), `${lang} ${key}`)
  }
  // The explanation of cues says what they are for, in the meaning of the help of the tool setting.
  assert.ok(/come to mind/.test(dict.en['memories.cues.about']))
  assert.ok(dict.zh['memories.cues.about'].includes('想起'))
})

test('every string the tab asks for exists in both languages: no key falls back to itself', () => {
  for (const lang of LANGS) {
    const t = translatorFor(lang, shared)
    const states = [
      ready(), ready({ phase: 'loading' }), ready({ phase: 'idle', answer: null }), failedState('unavailable'), failedState('unsupported'), failedState('failed'),
      ready({ query: 'x', text: 'x', answer: { ...ONE_STORE, memories: [], total: 0 } }), ready({ answer: { ...ONE_STORE, memories: [], total: 0 } }),
      openAt(0, { save: { phase: 'saving', code: null } }), openAt(0, { save: { phase: 'saved', code: null } }), openAt(0, { save: { phase: 'failed', code: 'cannot' } }),
      openAt(1, { memory: null, detail: { phase: 'loading', memory: null, code: null } }), openAt(1, { memory: null, detail: { phase: 'failed', memory: null, code: 'unknown' } }),
      openAt(1, { edit: { cues: ['a', 'b', 'c', 'd', 'e', 'f'], input: 'g' } }),
    ]
    for (const state of states) {
      const { tree } = renderTab({ lang, state, core: coreDone() })
      const text = textOf(tree)
      assert.ok(!/(^|\s)(memories|core|trial)\.[A-Za-z.]+/.test(text), `${lang}: a key shows as text: ${text.match(/(memories|core|trial)\.[A-Za-z.]+/)}`)
      assert.ok(!/undefined|\[object Object\]|NaN|null|\{\w+\}/.test(text), text)
    }
    assert.notEqual(t('memories.title'), 'memories.title')
  }
})

// ------------------------------------------------------------------ inside the page

const formState = () => ({ status: 'ready', value: { modules: { autoRecall: true }, advanced: { recallLimit: 5 }, external: { url: '' } }, base: {}, user: {}, revision: 1, writable: true })

function renderPage({ tab = 'memories', lang = 'en', memoriesState, coreState, form = { state: formState(), mutate: async () => true } } = {}) {
  const loaded = load({
    states: (init) => {
      if (init === 'overview') return tab
      if (memoriesState && init && typeof init === 'object' && 'detail' in init && 'edit' in init && 'phase' in init) return memoriesState
      if (coreState && init && typeof init === 'object' && 'phase' in init && 'busy' in init) return coreState
      return init
    },
  })
  const t = translatorFor(lang, loaded)
  const props = { view: 'page', t, form, fetch: async () => ({ ok: false, status: 503 }) }
  return { tree: expand(loaded.internals.SettingsPage(props)), t }
}

test('the page: the Memories tab comes right after the Retrieval tab, and its panel is on that tab only', () => {
  for (const lang of LANGS) {
    const { tree, t } = renderPage({ lang, tab: 'overview' })
    const tabs = withRole(withRole(tree, 'tablist')[0], 'tab')
    assert.deepEqual(tabs.map((tab) => tab.props.id.replace('feiyu-memgate-tab-', '')), ['overview', 'features', 'retrieval', 'memories', 'advanced', 'changelog', 'feedback'])
    assert.equal(textOf(tabs[3]), t('tab.memories'))
  }
  for (const tab of ['overview', 'features', 'retrieval', 'advanced', 'changelog', 'feedback']) {
    const { tree } = renderPage({ tab })
    assert.equal(withClass(tree, 'fmg-mem').length, 0, tab)
    assert.equal(findAll(tree, (n) => n.type === 'section' && n.props['aria-label'] === 'Stored memories').length, 0, tab)
  }
})

test('the page: on the Memories tab the list is drawn from the state the page keeps, and before it is read the tab says so', () => {
  for (const lang of LANGS) {
    const first = renderPage({ lang })
    assert.ok(textOf(first.tree).includes(first.t('memories.loading')), 'the first state of a page that has not read yet')
    const { tree, t } = renderPage({ lang, memoriesState: ready() })
    assert.equal(withClass(tree, 'fmg-mem').length, 2)
    assert.ok(textOf(tree).includes(t('memories.total', { count: 57 })))
    assert.equal(withRole(tree, 'tabpanel')[0].props['aria-labelledby'], 'feiyu-memgate-tab-memories')
  }
})

test('the page: the Memories tab does not depend on the settings form', () => {
  for (const form of [null, { state: { status: 'unavailable' } }, { state: { status: 'loading' } }]) {
    const { tree, t } = renderPage({ form, memoriesState: ready() })
    assert.equal(withClass(tree, 'fmg-mem').length, 2)
    assert.ok(textOf(tree).includes(t('memories.title')))
  }
})

test('the page: an open memory gets the core memory button from the core state the page keeps', () => {
  const { tree, t } = renderPage({ memoriesState: openAt(0), coreState: coreDone() })
  assert.equal(labelled(withClass(tree, 'fmg-mem__detail')[0], t('core.add')).length, 1)
  assert.equal(labelled(renderPage({ memoriesState: openAt(0) }).tree, 'Add to core memory').length, 0, 'no core answer yet: no button')
})

test('the page: the hooks are asked to read when the tab is shown, the core memory too, and a save does not read the list', () => {
  const page = fs.readFileSync(new URL('../client/src/view/page.cjs', import.meta.url), 'utf8')
  assert.ok(page.includes("useMemories(fetchImpl, tab === 'memories')"), 'the list is read when the Memories tab is first shown')
  assert.ok(page.includes("useCore(fetchImpl, tab === 'retrieval' || tab === 'memories')"), 'core memory is read there too, for its button')
  assert.ok(page.includes('h(MemoriesTab, { t, memories, core })'))
  const hooks = fs.readFileSync(new URL('../client/src/hooks.cjs', import.meta.url), 'utf8')
  assert.ok(!/setInterval/.test(hooks.slice(hooks.indexOf('function useMemories'))), 'the list is not polled')
})

// ------------------------------------------------------------------ replaced memories: the tag and taking the mark off

const MARKED = mem('m-5', 'Lives in Beijing', { fields: { kind: 'event', superseded_by: 'm-6' } })
const MARKED_PAGE = { ...ONE_STORE, memories: [MARKED, mem('m-6', 'Lives in Hangzhou now', { cues: ['home town'] })], total: 2, offset: 0 }
const MARKED_WHOLE = { source: 'memories', id: 'm-5', text: 'Lives in Beijing, near the park', length: 31, fields: { kind: 'event', superseded_by: 'm-6' } }
const UNMARKED_WHOLE = { source: 'memories', id: 'm-6', text: 'Lives in Hangzhou now, near the lake', length: 36 }

test('postReplaced(): one POST to the memories route that takes the mark off (by is null); nothing goes into the address', async () => {
  const calls = []
  const fetchImpl = async (route, init) => {
    calls.push({ route, init })
    return { ok: true, status: 200, json: async () => ({ ok: true, by: null }) }
  }
  assert.deepEqual(await postReplaced(fetchImpl, { source: 'memories', id: 'm 5/ä?x=1' }), { ok: true, by: null })
  assert.deepEqual(JSON.parse(calls[0].init.body), { action: 'replaced', source: 'memories', id: 'm 5/ä?x=1', by: null })
  assert.equal(calls[0].route, 'feiyu-memgate/memories')
  assert.equal(calls[0].init.method, 'POST')
  assert.equal(calls[0].init.credentials, 'same-origin')
  await assert.rejects(() => postReplaced(async () => ({ ok: false, status: 403 }), { source: 's', id: 'i' }), (error) => error.code === 'HTTP 403')
  await assert.rejects(() => postReplaced(async () => { throw new TypeError('Failed to fetch') }, { source: 's', id: 'i' }), TypeError)
})

test('rows(): the mark of a replaced memory is kept in its fields, an odd one is left out; isReplaced() and replacedErrorKey() say what the tab needs', () => {
  const [marked, plainRow] = plain(memories.rows(MARKED_PAGE))
  assert.deepEqual(marked.fields, { kind: 'event', superseded_by: 'm-6' })
  assert.deepEqual(plainRow.fields, {})
  assert.equal(memories.isReplaced(marked.fields), true)
  assert.equal(memories.isReplaced(plainRow.fields), false)
  for (const odd of [undefined, null, 'x', {}, { superseded_by: '' }, { superseded_by: 5 }, { superseded_by: null }]) assert.equal(memories.isReplaced(odd), false, JSON.stringify(odd))
  const odd = plain(memories.rows({ memories: [mem('a', 'x', { fields: { superseded_by: 5 } }), mem('b', 'y', { fields: { superseded_by: '' } })] }))
  assert.deepEqual(odd.map((r) => r.fields), [{}, {}])
  assert.deepEqual(['unknown', 'cannot', 'failed', 'unsupported', 'x', undefined].map(memories.replacedErrorKey), [
    'memories.replaced.unknown', 'memories.replaced.cannot', 'memories.replaced.failed', 'memories.replaced.failed', 'memories.replaced.failed', 'memories.replaced.failed',
  ])
})

test('detail(): replaced follows the memory that was read, and the row until then', () => {
  const [row] = memories.rows(MARKED_PAGE)
  assert.equal(memories.detail(row, null).replaced, true)
  assert.equal(memories.detail(row, MARKED_WHOLE).replaced, true)
  assert.equal(memories.detail(row, { ...MARKED_WHOLE, fields: { kind: 'event' } }).replaced, false, 'the stored memory is the truth')
  assert.equal(memories.detail(row, { source: 'memories', id: 'm-5', text: 'x', length: 1 }).replaced, false, 'a read memory with no fields has no mark: the gateway leaves empty fields out')
  const [, other] = memories.rows(MARKED_PAGE)
  assert.equal(memories.detail(other, UNMARKED_WHOLE).replaced, false)
})

test('withoutReplaced() and withoutMark(): the mark is gone from one row and from a read memory, the other fields stay, nothing is changed in place', () => {
  const [row] = memories.rows(MARKED_PAGE)
  const before = JSON.stringify(MARKED_PAGE)
  const next = memories.withoutReplaced(MARKED_PAGE, row.key)
  assert.equal(JSON.stringify(MARKED_PAGE), before)
  assert.deepEqual(plain(next.memories[0].fields), { kind: 'event' })
  assert.deepEqual(plain(next.memories[1]), plain(MARKED_PAGE.memories[1]))
  assert.equal(next.total, 2)
  const only = memories.withoutReplaced({ ...MARKED_PAGE, memories: [mem('m-5', 'x', { fields: { superseded_by: 'm-6' } })] }, row.key)
  assert.ok(!('fields' in only.memories[0]), 'no field left, no key')
  assert.equal(memories.withoutReplaced(MARKED_PAGE, 'memories\nnope'), MARKED_PAGE, 'a row that is not there: the same answer')
  assert.equal(memories.withoutReplaced(null, row.key), null)
  assert.deepEqual(plain(memories.withoutMark(MARKED_WHOLE)), { source: 'memories', id: 'm-5', text: 'Lives in Beijing, near the park', length: 31, fields: { kind: 'event' } })
  assert.ok(!('fields' in memories.withoutMark({ ...MARKED_WHOLE, fields: { superseded_by: 'm-6' } })))
  assert.equal(memories.withoutMark(null), null)
})

test('unmark(): one POST that takes the mark off; the row, the open memory and the tag show it at once, and the list is not read again', async () => {
  const s = await shown({ lists: [MARKED_PAGE], gets: [{ ok: true, memory: MARKED_WHOLE }], marks: [{ ok: true, by: null }] })
  const row = await open(s, 0)
  assert.equal(await s.now().unmark(), true)
  assert.deepEqual(s.calls.filter((c) => c.action === 'replaced'), [{ action: 'replaced', source: 'memories', id: 'm-5', by: null }])
  const after = s.now()
  assert.deepEqual(plain(after.mark), { phase: 'idle', code: null })
  assert.equal(memories.isReplaced(memories.rows(after.answer).find((r) => r.key === row.key).fields), false)
  assert.equal(memories.detail(row, after.detail.memory).replaced, false)
  assert.deepEqual(plain(after.detail.memory.fields), { kind: 'event' })
  assert.equal(s.listed().length, 1, 'the list is not read again')
  assert.equal(await s.now().unmark(), false, 'nothing to take off any more: nothing is sent')
  assert.equal(s.calls.filter((c) => c.action === 'replaced').length, 1)
})

test('unmark(): while a request is on its way a second press does nothing; for a memory that has no mark, or is not read yet, nothing is sent', async () => {
  let release
  const s = await shown({ lists: [MARKED_PAGE], gets: [{ ok: true, memory: MARKED_WHOLE }, { ok: true, memory: UNMARKED_WHOLE }], marks: [() => new Promise((resolve) => { release = () => resolve({ ok: true, by: null }) })] })
  assert.equal(await s.now().unmark(), false, 'nothing open')
  const row = memories.rows(s.now().answer)[0]
  s.now().toggle(row)
  assert.equal(await s.now().unmark(), false, 'not read yet')
  await tick()
  const pending = s.now().unmark()
  assert.deepEqual(plain(s.now().mark), { phase: 'working', code: null })
  assert.equal(await s.now().unmark(), false)
  release()
  assert.equal(await pending, true)
  assert.equal(s.calls.filter((c) => c.action === 'replaced').length, 1)
  const other = memories.rows(s.now().answer)[1]
  s.now().toggle(other)
  await tick()
  assert.equal(await s.now().unmark(), false, 'this memory has no mark')
  assert.equal(s.calls.filter((c) => c.action === 'replaced').length, 1)
})

test('unmark(): a refused request says why and keeps the mark; the next try clears the line; opening another memory clears it too', async () => {
  const s = await shown({ lists: [MARKED_PAGE], gets: [{ ok: true, memory: MARKED_WHOLE }, { ok: true, memory: UNMARKED_WHOLE }, { ok: true, memory: MARKED_WHOLE }], marks: [{ ok: false, code: 'unknown' }, { ok: false, code: 'cannot' }, { ok: false, code: 'unsupported' }, { ok: false }, new TypeError('Failed to fetch'), { ok: true, by: null }] })
  const row = await open(s, 0)
  const codes = []
  for (let i = 0; i < 5; i += 1) {
    assert.equal(await s.now().unmark(), false)
    const state = s.now()
    assert.equal(state.mark.phase, 'failed')
    codes.push(state.mark.code)
    assert.equal(memories.isReplaced(memories.rows(state.answer).find((r) => r.key === row.key).fields), true, 'the mark is still there')
    assert.equal(memories.detail(row, state.detail.memory).replaced, true)
  }
  assert.deepEqual(codes, ['unknown', 'cannot', 'unsupported', 'failed', 'failed'])
  s.now().toggle(memories.rows(s.now().answer)[1])
  assert.deepEqual(plain(s.now().mark), { phase: 'idle', code: null }, 'another memory: the line is gone')
  await tick()
  s.now().toggle(row)
  await tick()
  assert.equal(await s.now().unmark(), true)
  assert.deepEqual(plain(s.now().mark), { phase: 'idle', code: null })
})

test('unmark(): an answer that arrives after the memory was closed only updates its row', async () => {
  let release
  const s = await shown({ lists: [MARKED_PAGE], gets: [{ ok: true, memory: MARKED_WHOLE }, { ok: true, memory: UNMARKED_WHOLE }], marks: [() => new Promise((resolve) => { release = () => resolve({ ok: true, by: null }) })] })
  const row = await open(s, 0)
  const pending = s.now().unmark()
  s.now().toggle(memories.rows(s.now().answer)[1])
  await tick()
  release()
  assert.equal(await pending, true)
  const state = s.now()
  assert.equal(state.open.id, 'm-6', 'the other memory is still open')
  assert.deepEqual(plain(state.mark), { phase: 'idle', code: null })
  assert.deepEqual(plain(state.detail.memory), UNMARKED_WHOLE)
  assert.equal(memories.isReplaced(memories.rows(state.answer).find((r) => r.key === row.key).fields), false)
})

test('MemoriesTab: a replaced memory has the tag in the list and in its open view, in both languages; the others have none', () => {
  for (const lang of LANGS) {
    const closed = renderTab({ lang, state: ready({ answer: MARKED_PAGE }) })
    const label = closed.t('memories.replaced')
    assert.deepEqual(memRows(closed.tree).map((row) => withClass(row, 'fmg-tag').map(textOf).filter((x) => x === label)), [[label], []])
    const opened = renderTab({ lang, state: openAt(0, { answer: MARKED_PAGE, memory: MARKED_WHOLE }) })
    const [detail] = withClass(opened.tree, 'fmg-mem__detail')
    assert.deepEqual(withClass(detail, 'fmg-tag').map(textOf), [label], 'the open view has it too')
    const unmarkedOpen = renderTab({ lang, state: openAt(1, { answer: MARKED_PAGE, memory: UNMARKED_WHOLE }) })
    assert.deepEqual(withClass(withClass(unmarkedOpen.tree, 'fmg-mem__detail')[0], 'fmg-tag').map(textOf), [])
    assert.deepEqual(labelled(unmarkedOpen.tree, unmarkedOpen.t('memories.replaced.remove')), [], 'no control for a memory with no mark')
  }
  assert.equal(renderTab().t('memories.replaced'), 'Replaced')
  assert.equal(renderTab({ lang: 'zh' }).t('memories.replaced'), '已被取代')
})

test('MemoriesTab: the open view of a replaced memory has one control that takes the mark off; it is off while the request is on its way and says why when it failed', () => {
  for (const lang of LANGS) {
    const opened = renderTab({ lang, state: openAt(0, { answer: MARKED_PAGE, memory: MARKED_WHOLE }) })
    const [detail] = withClass(opened.tree, 'fmg-mem__detail')
    const remove = labelled(detail, opened.t('memories.replaced.remove'))
    assert.equal(remove.length, 1)
    assert.equal(remove[0].props.disabled, undefined)
    remove[0].props.onClick()
    assert.deepEqual(opened.calls.filter((c) => c[0] === 'unmark'), [['unmark']])
    const working = renderTab({ lang, state: openAt(0, { answer: MARKED_PAGE, memory: MARKED_WHOLE, mark: { phase: 'working', code: null } }) })
    const busy = labelled(withClass(working.tree, 'fmg-mem__detail')[0], working.t('memories.replaced.removing'))
    assert.equal(busy.length, 1)
    assert.equal(busy[0].props.disabled, true)
    for (const [code, key] of [['unknown', 'memories.replaced.unknown'], ['cannot', 'memories.replaced.cannot'], ['unsupported', 'memories.replaced.failed'], ['failed', 'memories.replaced.failed'], ['new', 'memories.replaced.failed']]) {
      const failed = renderTab({ lang, state: openAt(0, { answer: MARKED_PAGE, memory: MARKED_WHOLE, mark: { phase: 'failed', code } }) })
      const box = withClass(failed.tree, 'fmg-mem__detail')[0]
      assert.deepEqual(withRole(box, 'alert').map(textOf), [failed.t(key)], `${lang} ${code}`)
      assert.equal(labelled(box, failed.t('memories.replaced.remove'))[0].props.disabled, undefined, 'and can be tried again')
    }
    // Not read yet: the tag shows, the control waits for the stored memory.
    const loading = renderTab({ lang, state: openAt(0, { answer: MARKED_PAGE, memory: null, detail: { phase: 'loading', memory: null, code: null } }) })
    assert.deepEqual(labelled(loading.tree, loading.t('memories.replaced.remove')), [])
    assert.ok(textOf(withClass(loading.tree, 'fmg-mem__detail')[0]).includes(loading.t('memories.replaced')))
  }
  assert.equal(renderTab().t('memories.replaced.remove'), 'Remove the mark')
  assert.equal(renderTab({ lang: 'zh' }).t('memories.replaced.remove'), '取消标记')
})

test('the texts of the replaced mark exist in both languages with no key falling back to itself', () => {
  const dict = plain(shared.internals.dictionaries())
  const keys = ['memories.replaced', 'memories.replaced.about', 'memories.replaced.remove', 'memories.replaced.removing', 'memories.replaced.unknown', 'memories.replaced.cannot', 'memories.replaced.failed']
  for (const key of keys) for (const lang of LANGS) {
    assert.equal(typeof dict[lang][key], 'string', `${lang} ${key}`)
    assert.ok(dict[lang][key].length > 0 && !/—|–/.test(dict[lang][key]), `${lang} ${key}`)
    assert.ok(!/manage|route|endpoint|\bAPI\b|superseded/i.test(dict[lang][key]), `${lang} ${key}: no jargon`)
  }
  for (const lang of LANGS) {
    for (const state of [openAt(0, { answer: MARKED_PAGE, memory: MARKED_WHOLE }), openAt(0, { answer: MARKED_PAGE, memory: MARKED_WHOLE, mark: { phase: 'working', code: null } }), openAt(0, { answer: MARKED_PAGE, memory: MARKED_WHOLE, mark: { phase: 'failed', code: 'cannot' } })]) {
      const text = textOf(renderTab({ lang, state }).tree)
      assert.ok(!/memories\.replaced/.test(text), text)
    }
  }
})

// ------------------------------------------------------------------ mood (the plugin's advanced.toolMoods)

const MOOD_WORDS = { sad: ['Sad', '难过'], angry: ['Angry', '生气'], anxious: ['Anxious', '焦虑'], tired: ['Tired', '疲惫'], lonely: ['Lonely', '孤单'], happy: ['Happy', '开心'] }

test('a stored mood: rows() keeps it, detail() names it after the type and before the event date, and a mood the page has no word for is left out', () => {
  const page = { ok: true, memories: [listed('m-1', 'When tired, short answers help', { fields: { kind: 'preference', mood: 'tired', event_date: '2026-10-20' } }), listed('m-2', 'x', { fields: { mood: 7 } }), listed('m-3', 'y', { fields: { mood: 'bored' } })], total: 3, offset: 0, stores: [] }
  const [one, two, three] = memories.rows(page)
  assert.deepEqual(plain(one.fields), { kind: 'preference', mood: 'tired', event_date: '2026-10-20' })
  assert.deepEqual(plain(two.fields), {}, 'not a string: not kept')
  assert.deepEqual(plain(memories.detail(one, null)).facts, [{ key: 'trial.kind.preference', values: {} }, { key: 'trial.mood.tired', values: {} }, { key: 'trial.field.eventDate', values: { date: '2026-10-20' } }])
  assert.deepEqual(plain(memories.detail(one, { source: 'memories', id: 'm-1', text: 'a', length: 1, fields: { mood: 'lonely' } })).facts, [{ key: 'trial.mood.lonely', values: {} }], 'the stored memory is the truth')
  assert.deepEqual(plain(memories.detail(three, null)).facts, [])
})

test('MemoriesTab: an open memory shows its mood beside its type, in both languages', () => {
  for (const lang of LANGS) {
    const moody = renderTab({ lang, state: openAt(0, { memory: { ...WHOLE_1, fields: { kind: 'plan', mood: 'anxious' } } }) })
    assert.deepEqual(withClass(withClass(moody.tree, 'fmg-mem__detail')[0], 'fmg-core__facts').map(textOf).join('\n'), [moody.t('trial.kind.plan'), moody.t('trial.mood.anxious')].join('\n'))
  }
})

test('the texts: each of the six moods has a word in both languages', () => {
  const dict = plain(shared.internals.dictionaries())
  for (const [mood, [en, zh]] of Object.entries(MOOD_WORDS)) assert.deepEqual([dict.en['trial.mood.' + mood], dict.zh['trial.mood.' + mood]], [en, zh], mood)
  assert.equal(Object.keys(dict.en).filter((key) => key.startsWith('trial.mood.')).length, 6)
})
