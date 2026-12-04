// Core memory on the settings page (Retrieval tab): the model that turns the core route's answer into rows,
// the two calls, the hook that keeps the answer and the marks, the panel, its place in the page, the "add to
// core memory" button of the recall trial and the preview's made-up answers. React is the stand-in of
// tests/helpers/client-harness.js, which has no state; the hook is run with a small state-keeping React of its
// own (hookHost below).
import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import { createRequire } from 'node:module'
import { CORE_MODES, applyCoreMark, coreFor, trialFor } from '../scripts/preview/scenarios.mjs'
import { expand, findAll, load, plain, textOf, translatorFor, withClass, withRole } from './helpers/client-harness.js'

const require = createRequire(import.meta.url)
const core = require('../client/src/model/core.cjs')
const { fetchCore, postCore } = require('../client/src/net.cjs')
const { CORE_ROUTE } = require('../client/src/constants.cjs')

const tick = () => new Promise((resolve) => setImmediate(resolve))
const LANGS = ['en', 'zh']
const shared = load()

const item = (id, text, extra = {}) => ({ source: 'memories', id, text, ...extra })
// One of every kind of row: picked by a rule, added by the owner, left out, removed with and without its text.
const ANSWER = {
  ok: true,
  day: '2026-11-28',
  core: [
    item('r-1', 'Lives in Hangzhou', { date: '2026-10-01', how: 'rule' }),
    item('a-1', 'Has a black cat called Coal', { how: 'added' }),
  ],
  leftOut: [item('l-1', 'Goes hiking every October', { date: '2026-09-01' })],
  removed: [item('x-1', 'Used to live in Ningbo'), { source: 'memories', id: 'x-2' }],
  characters: 45,
  budget: 800,
}
const EMPTY = { ok: true, day: '2026-11-28', core: [], leftOut: [], removed: [], characters: 0, budget: 800, rule: 'none' }

// ------------------------------------------------------------------ model/core.cjs

test('rows(): the core, what did not fit and what was taken out, each with the mark a button sends', () => {
  const list = plain(core.rows(ANSWER))
  assert.deepEqual(list.core, [
    { key: 'memories\nr-1', source: 'memories', id: 'r-1', text: 'Lives in Hangzhou', date: '2026-10-01', how: 'rule', mark: 'remove' },
    { key: 'memories\na-1', source: 'memories', id: 'a-1', text: 'Has a black cat called Coal', date: null, how: 'added', mark: 'none' },
  ])
  assert.deepEqual(list.leftOut, [{ key: 'memories\nl-1', source: 'memories', id: 'l-1', text: 'Goes hiking every October', date: '2026-09-01', how: null, mark: 'none' }])
  assert.deepEqual(list.removed.map((row) => [row.id, row.text, row.mark]), [['x-1', 'Used to live in Ningbo', 'none'], ['x-2', null, 'none']])
  assert.deepEqual(plain(core.rows(null)), { core: [], leftOut: [], removed: [] })
  assert.deepEqual(plain(core.rows({ ok: true })), { core: [], leftOut: [], removed: [] })
  assert.equal(core.keyOf('memories', 'r-1'), 'memories\nr-1')
})

test('rows(): a core item without a known way in is taken out with a remove mark, and one that is not an object is skipped', () => {
  const odd = plain(core.rows({ core: [item('o-1', 'x', { how: 'something' }), item('o-2', 'y'), null, 'text', 5] }))
  assert.deepEqual(odd.core.map((row) => [row.id, row.how, row.mark]), [['o-1', null, 'remove'], ['o-2', null, 'remove']])
})

test('summary(), isEmpty() and holds()', () => {
  assert.deepEqual(plain(core.summary(ANSWER)), { count: 2, characters: 45, budget: 800 })
  assert.deepEqual(plain(core.summary(null)), { count: 0, characters: 0, budget: 0 })
  assert.equal(core.isEmpty(ANSWER), false)
  assert.equal(core.isEmpty(EMPTY), true)
  assert.equal(core.isEmpty({ ...EMPTY, removed: [item('x-1', 'x')] }), false, 'a memory taken out is something to show')
  assert.equal(core.isEmpty({ ...EMPTY, leftOut: [item('l-1', 'x')] }), false)
  assert.equal(core.holds(ANSWER, 'memories', 'r-1'), true)
  assert.equal(core.holds(ANSWER, 'memories', 'l-1'), true, 'left out still counts: the owner added it')
  assert.equal(core.holds(ANSWER, 'memories', 'x-1'), false, 'taken out does not')
  assert.equal(core.holds(ANSWER, 'other', 'r-1'), false)
  assert.equal(core.holds(null, 'memories', 'r-1'), false)
})

test('canAdd(): a row of the trial needs a text, an id and a source', () => {
  assert.equal(core.canAdd({ text: 'x', id: 'a', source: 'memories' }), true)
  for (const row of [{ text: null, id: 'a', source: 'memories' }, { text: '', id: 'a', source: 'memories' }, { text: 'x', id: '', source: 'memories' }, { text: 'x', id: 'a', source: '' }, { text: 'x' }, null]) assert.equal(core.canAdd(row), false, JSON.stringify(row))
})

test('errorKey() and rowErrorKey(): a text for every code, and a failure for anything new', () => {
  for (const code of ['off', 'unavailable', 'unsupported', 'failed']) assert.equal(core.errorKey(code), 'core.' + code)
  for (const odd of ['network', 'HTTP 500', undefined, null, 'constructor', '__proto__']) assert.equal(core.errorKey(odd), 'core.failed', String(odd))
  assert.equal(core.rowErrorKey('unknown'), 'core.rowUnknown')
  for (const code of ['failed', 'unsupported', 'off', 'unavailable', undefined]) assert.equal(core.rowErrorKey(code), 'core.rowFailed', String(code))
})

// ------------------------------------------------------------------ the two calls

test('fetchCore() and postCore(): the document-relative core route, the conventions of the file, the parsed body', async () => {
  assert.equal(CORE_ROUTE, 'feiyu-memgate/core')
  const calls = []
  const fetchImpl = async (route, init) => {
    calls.push({ route, init })
    return { ok: true, status: 200, json: async () => EMPTY }
  }
  assert.deepEqual(await fetchCore(fetchImpl), EMPTY)
  assert.equal(calls[0].route, CORE_ROUTE)
  assert.equal(calls[0].init.method, undefined, 'a GET')
  assert.equal(calls[0].init.credentials, 'same-origin')
  assert.deepEqual(await postCore(fetchImpl, { source: 'memories', id: 'a', mark: 'add' }), EMPTY)
  assert.equal(calls[1].route, CORE_ROUTE)
  assert.equal(calls[1].init.method, 'POST')
  assert.equal(calls[1].init.credentials, 'same-origin')
  assert.equal(calls[1].init.headers['content-type'], 'application/json')
  assert.deepEqual(JSON.parse(calls[1].init.body), { source: 'memories', id: 'a', mark: 'add' })
  for (const call of [fetchCore, (f) => postCore(f, {})]) {
    await assert.rejects(() => call(async () => ({ ok: false, status: 403 })), (error) => error.code === 'HTTP 403')
    await assert.rejects(() => call(async () => { throw new TypeError('Failed to fetch') }), TypeError)
  }
})

// ------------------------------------------------------------------ the hook

// A page host with state that lives between renders, so that useCore can be driven the way React drives it.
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
      const out = internals.useCore(...args)
      for (const run of pending) run()
      return out
    },
    unmount() { for (const slot of slots) if (slot && typeof slot.cleanup === 'function') slot.cleanup() },
  }
}

// A fetch that answers the core route: `reads` and `marks` are lists of answers (or functions) used in turn.
function coreFetch({ reads = [], marks = [] } = {}) {
  const calls = []
  const fetchImpl = (route, init = {}) => {
    const post = init.method === 'POST'
    calls.push({ method: init.method || 'GET', body: post ? JSON.parse(init.body) : null })
    const queue = post ? marks : reads
    const next = queue.length > 1 ? queue.shift() : queue[0]
    return Promise.resolve(typeof next === 'function' ? next() : next).then((body) => {
      if (body instanceof Error) throw body
      return { ok: true, status: 200, json: async () => body }
    })
  }
  return { calls, fetchImpl }
}

test('useCore(): reads nothing until the tab is shown, then once, and keeps the answer', async () => {
  const { calls, fetchImpl } = coreFetch({ reads: [ANSWER] })
  const host = hookHost()
  let state = host.render(fetchImpl, false)
  assert.equal(state.phase, 'idle')
  await tick()
  assert.equal(calls.length, 0)
  state = host.render(fetchImpl, true)
  assert.equal(state.phase, 'idle', 'the effect has started the read, the answer is not here yet')
  await tick()
  state = host.render(fetchImpl, true)
  assert.deepEqual(calls, [{ method: 'GET', body: null }])
  assert.equal(state.phase, 'done')
  assert.deepEqual(plain(state.answer), ANSWER)
  assert.equal(state.code, null)
  host.render(fetchImpl, true)
  await tick()
  assert.equal(calls.length, 1, 'rendering again does not read again')
  host.render(fetchImpl, false)
  host.render(fetchImpl, true)
  await tick()
  assert.equal(calls.length, 2, 'showing the tab again reads again')
})

test('useCore(): an answer that is not ok, a refused read and a lost connection are each a failed state with a code', async () => {
  for (const [read, code] of [[{ ok: false, code: 'off' }, 'off'], [{ ok: false, code: 'unsupported' }, 'unsupported'], [{ ok: false }, 'failed'], [null, 'failed'], [new TypeError('Failed to fetch'), 'failed']]) {
    const { fetchImpl } = coreFetch({ reads: [read] })
    const host = hookHost()
    host.render(fetchImpl, true)
    await tick()
    const state = host.render(fetchImpl, true)
    assert.deepEqual([state.phase, state.answer, state.code], ['failed', null, code], String(read && read.code))
  }
  const refused = hookHost()
  refused.render(async () => ({ ok: false, status: 403 }), true)
  await tick()
  assert.equal(refused.render(async () => ({ ok: false, status: 403 }), true).code, 'failed')
})

test('useCore(): reload() reads again, keeping the old answer on screen meanwhile; an older answer never replaces a newer one', async () => {
  let release
  const slow = () => new Promise((resolve) => { release = () => resolve(ANSWER) })
  const { calls, fetchImpl } = coreFetch({ reads: [slow, EMPTY] })
  const host = hookHost()
  const first = host.render(fetchImpl, true)
  await tick()
  const second = host.render(fetchImpl, true)
  second.reload() // a newer read, answered at once
  await tick()
  release() // the older read arrives late
  await tick()
  const state = host.render(fetchImpl, true)
  assert.equal(calls.length, 2)
  assert.deepEqual(plain(state.answer), EMPTY)
  assert.equal(first.phase, 'idle')
})

test('useCore(): reload() after a good answer keeps it while the new read is on its way', async () => {
  let release
  const { fetchImpl } = coreFetch({ reads: [ANSWER, () => new Promise((resolve) => { release = () => resolve(EMPTY) })] })
  const host = hookHost()
  host.render(fetchImpl, true)
  await tick()
  host.render(fetchImpl, true).reload()
  const during = host.render(fetchImpl, true)
  assert.equal(during.phase, 'done')
  assert.deepEqual(plain(during.answer), ANSWER)
  release()
  await tick()
  assert.deepEqual(plain(host.render(fetchImpl, true).answer), EMPTY)
})

test('useCore(): a mark is one POST, the row is busy meanwhile, and the list is read again after an ok one', async () => {
  let release
  const { calls, fetchImpl } = coreFetch({ reads: [ANSWER, EMPTY], marks: [() => new Promise((resolve) => { release = () => resolve({ ok: true, changed: 1 }) })] })
  const host = hookHost()
  host.render(fetchImpl, true)
  await tick()
  const key = core.keyOf('memories', 'r-1')
  const done = host.render(fetchImpl, true).mark(key, { source: 'memories', id: 'r-1', mark: 'remove' })
  const busy = host.render(fetchImpl, true)
  assert.deepEqual(plain(busy.busy), { [key]: true })
  const again = await busy.mark(key, { source: 'memories', id: 'r-1', mark: 'remove' })
  assert.equal(again, false, 'a second press while one is on its way does nothing')
  release()
  assert.equal(await done, true)
  assert.deepEqual(calls.map((call) => [call.method, call.body]), [['GET', null], ['POST', { source: 'memories', id: 'r-1', mark: 'remove' }], ['GET', null]])
  const after = host.render(fetchImpl, true)
  assert.deepEqual(plain(after.busy), {})
  assert.deepEqual(plain(after.errors), {})
  assert.deepEqual(plain(after.answer), EMPTY, 'the list is the new answer')
})

test('useCore(): a refused mark leaves the list as it was, frees the row and says why under it; the next try clears that', async () => {
  const { calls, fetchImpl } = coreFetch({ reads: [ANSWER], marks: [{ ok: false, code: 'unknown' }, new TypeError('Failed to fetch'), { ok: false }, { ok: true, changed: 1 }] })
  const host = hookHost()
  host.render(fetchImpl, true)
  await tick()
  const key = core.keyOf('memories', 'a-1')
  const body = { source: 'memories', id: 'a-1', mark: 'none' }
  const errors = []
  for (let i = 0; i < 3; i += 1) {
    assert.equal(await host.render(fetchImpl, true).mark(key, body), false)
    const state = host.render(fetchImpl, true)
    errors.push(state.errors[key])
    assert.deepEqual(plain(state.busy), {})
    assert.deepEqual(plain(state.answer), ANSWER, 'the list is as it was')
  }
  assert.deepEqual(errors, ['unknown', 'failed', 'failed'])
  assert.equal(calls.filter((call) => call.method === 'GET').length, 1, 'no read after a refusal')
  assert.equal(await host.render(fetchImpl, true).mark(key, body), true)
  assert.deepEqual(plain(host.render(fetchImpl, true).errors), {}, 'a good change clears the line under its row')
})

test('useCore(): the answer to a mark is read again even when the list could not be read afterwards', async () => {
  const { fetchImpl } = coreFetch({ reads: [ANSWER, { ok: false, code: 'failed' }], marks: [{ ok: true, changed: 1 }] })
  const host = hookHost()
  host.render(fetchImpl, true)
  await tick()
  const key = core.keyOf('memories', 'r-1')
  assert.equal(await host.render(fetchImpl, true).mark(key, { source: 'memories', id: 'r-1', mark: 'remove' }), true)
  const state = host.render(fetchImpl, true)
  assert.deepEqual([state.phase, state.code, plain(state.busy)], ['failed', 'failed', {}])
})

test('useCore(): refreshSoon() reads once a moment later, and nothing happens after the page is gone', async () => {
  const { calls, fetchImpl } = coreFetch({ reads: [ANSWER] })
  const host = hookHost()
  host.render(fetchImpl, false).refreshSoon()
  assert.equal(calls.length, 0, 'not at once')
  host.unmount()
  await new Promise((resolve) => setTimeout(resolve, 1700))
  assert.equal(calls.length, 0, 'the page was gone')
  const live = hookHost()
  live.render(fetchImpl, false).refreshSoon()
  await new Promise((resolve) => setTimeout(resolve, 1700))
  assert.equal(calls.length, 1)
})

// ------------------------------------------------------------------ the panel

const done = (answer, extra = {}) => ({ phase: 'done', answer, code: null, busy: {}, errors: {}, ...extra })
const failed = (code) => ({ phase: 'failed', answer: null, code, busy: {}, errors: {} })

// A core state as the hook hands it, with the calls the panel makes recorded.
function stateOf(base) {
  const calls = { reload: 0, marks: [] }
  return { ...base, calls, reload: () => { calls.reload += 1 }, mark: (key, body) => { calls.marks.push({ key, body }); return Promise.resolve(true) } }
}

function renderPanel({ lang = 'en', state }) {
  const t = translatorFor(lang, shared)
  const handed = stateOf(state)
  return { tree: expand(shared.internals.CorePanel({ t, core: handed })), t, calls: handed.calls }
}
const buttonsOf = (tree) => findAll(tree, (n) => n.type === 'button')
const rowsIn = (tree) => withClass(tree, 'fmg-core__row')

test('CorePanel: before the first answer it says it is reading', () => {
  for (const lang of LANGS) {
    for (const state of [{ phase: 'idle', answer: null, code: null, busy: {}, errors: {} }, { phase: 'loading', answer: null, code: null, busy: {}, errors: {} }]) {
      const { tree, t } = renderPanel({ lang, state })
      assert.equal(tree.props.className, 'fmg-core')
      assert.equal(textOf(withRole(tree, 'status')[0]), t('core.loading'))
      assert.equal(buttonsOf(tree).length, 0)
    }
  }
})

test('CorePanel: off, unavailable, unsupported and failed each say their own thing, and the ones that can be retried have the button', () => {
  const want = {
    off: { zh: '打开上面的开关并保存之后，这里会列出每次对话开头交给模型的那几条记忆。', retry: false },
    unavailable: { zh: '记忆还没有准备好，稍后再看。', retry: true },
    unsupported: { zh: '这个网关没有打开核心记忆。用自己的网关时，要在它的配置里加上 [standing] 和客户端的 standing、standing_edit。', retry: false },
    failed: { retry: true },
  }
  for (const lang of LANGS) {
    for (const [code, expected] of Object.entries(want)) {
      const { tree, t, calls } = renderPanel({ lang, state: failed(code) })
      const text = textOf(tree)
      assert.ok(text.includes(t('core.' + code)), `${lang} ${code}`)
      assert.notEqual(t('core.' + code), 'core.' + code)
      if (lang === 'zh' && expected.zh) assert.equal(t('core.' + code), expected.zh)
      const buttons = buttonsOf(tree)
      assert.equal(buttons.length, expected.retry ? 1 : 0, `${lang} ${code}`)
      if (expected.retry) {
        assert.equal(textOf(buttons[0]), t('core.retry'))
        buttons[0].props.onClick()
        assert.equal(calls.reload, 1)
      }
      assert.equal(rowsIn(tree).length, 0)
    }
    // A failure is a warning that interrupts; news that can wait is a status.
    assert.equal(withRole(renderPanel({ lang, state: failed('failed') }).tree, 'alert').length, 1)
    assert.equal(withRole(renderPanel({ lang, state: failed('off') }).tree, 'alert').length, 0)
    assert.equal(withRole(renderPanel({ lang, state: failed('unsupported') }).tree, 'alert').length, 0)
    assert.equal(withRole(renderPanel({ lang, state: failed('something-new') }).tree, 'alert').length, 1, 'anything new reads as a failure')
  }
})

test('CorePanel: a good answer has one summary line, the core rows with their tags, and the three kinds of lists in order', () => {
  for (const lang of LANGS) {
    const { tree, t } = renderPanel({ lang, state: done(ANSWER) })
    const text = textOf(tree)
    assert.ok(text.includes(t('core.summary', { count: 2, characters: 45, budget: 800 })))
    assert.ok(!text.includes(t('core.empty')))
    const rows = rowsIn(tree)
    assert.equal(rows.length, 5)
    const texts = rows.map((row) => textOf(withClass(row, 'fmg-core__text')[0]))
    assert.deepEqual(texts, ['Lives in Hangzhou', 'Has a black cat called Coal', 'Goes hiking every October', 'Used to live in Ningbo', t('core.gone')])
    // The core rows: the date, how it got there, and the button that takes it out.
    assert.ok(textOf(withClass(rows[0], 'fmg-core__facts')[0]).includes('2026-10-01'))
    assert.deepEqual(withClass(rows[0], 'fmg-tag').map(textOf), [t('core.how.rule')])
    assert.deepEqual(withClass(rows[1], 'fmg-tag').map(textOf), [t('core.how.added')])
    assert.deepEqual(rows.slice(0, 3).map((row) => buttonsOf(row).map(textOf)), [[t('core.takeOut')], [t('core.takeOut')], [t('core.takeOut')]])
    assert.deepEqual(rows.slice(3).map((row) => buttonsOf(row).map(textOf)), [[t('core.restore')], [t('core.restore')]])
    // The headings and the sentence about the limit come with their lists.
    assert.deepEqual(withClass(tree, 'fmg-core__heading').map(textOf), [t('core.leftOutTitle'), t('core.removedTitle')])
    assert.ok(text.includes(t('core.leftOutNote', { budget: 800 })))
    assert.equal(withClass(tree, 'fmg-group').length, 3)
    for (const part of withClass(tree, 'fmg-group')) assert.equal(findAll(part, (n) => n.type === 'ul')[0].props.className, 'fmg-rows')
    assert.ok(!/undefined|\[object Object\]|NaN|null|\{\w+\}/.test(text), text)
  }
  const zh = renderPanel({ lang: 'zh', state: done(ANSWER) })
  assert.ok(textOf(zh.tree).includes('今天 2 条，共 45 / 800 字'))
  assert.deepEqual(withClass(zh.tree, 'fmg-core__heading').map(textOf), ['加了但放不下', '你移出的'])
  assert.equal(zh.t('core.gone'), '这条记忆已经不在了')
})

test('CorePanel: the summary is singular for one memory, and the lists that are empty are not drawn', () => {
  const one = { ...EMPTY, core: [item('r-1', 'Lives in Hangzhou', { how: 'rule' })], characters: 17 }
  const en = renderPanel({ state: done(one) })
  assert.ok(textOf(en.tree).includes(en.t('core.summaryOne', { characters: 17, budget: 800 })))
  assert.equal(en.t('core.summaryOne', { characters: 17, budget: 800 }), 'Today: 1 memory, 17 of 800 characters')
  assert.equal(renderPanel({ lang: 'zh', state: done(one) }).t('core.summaryOne', { characters: 17, budget: 800 }), '今天 1 条，共 17 / 800 字')
  assert.equal(withClass(en.tree, 'fmg-core__heading').length, 0)
  assert.equal(withClass(en.tree, 'fmg-group').length, 1)
  const gone = renderPanel({ state: done({ ...EMPTY, removed: [item('x-1', 'Used to live in Ningbo')] }) })
  assert.deepEqual(withClass(gone.tree, 'fmg-core__heading').map(textOf), [gone.t('core.removedTitle')])
  assert.ok(textOf(gone.tree).includes(gone.t('core.summary', { count: 0, characters: 0, budget: 800 })))
  assert.ok(!textOf(gone.tree).includes(gone.t('core.empty')), 'something taken out is not an empty page')
})

test('CorePanel: nothing at all says how to get a first core memory, and mentions the type only when the rule is on', () => {
  const NONE = '现在还没有核心记忆。在下面“试一下召回”里找到想让它一直记得的那一条，点“加入核心记忆”。'
  const RULE = '保存时类型是“身份”的记忆也会自动选进来；类型要打开“记忆工具多填两项”才有。'
  for (const lang of LANGS) {
    for (const answer of [EMPTY, { ...EMPTY, rule: undefined }, { ...EMPTY, rule: 'something-new' }]) {
      const { tree, t } = renderPanel({ lang, state: done(answer) })
      assert.equal(textOf(withRole(tree, 'status')[0]), t('core.empty'))
      assert.equal(rowsIn(tree).length, 0)
      assert.equal(buttonsOf(tree).length, 0)
      assert.equal(withClass(tree, 'fmg-group').length, 0)
    }
    const { tree, t } = renderPanel({ lang, state: done({ ...EMPTY, rule: 'identity' }) })
    assert.equal(textOf(withRole(tree, 'status')[0]), t('core.emptyIdentity'))
    assert.ok(t('core.emptyIdentity').startsWith(t('core.empty')), 'the rule text is the plain one and one more sentence')
    for (const bad of ['undefined', '[object Object]', '{']) assert.ok(!t('core.emptyIdentity').includes(bad), bad)
    assert.ok(!t('core.empty').includes('automatic') && !t('core.empty').includes('自动'), 'no promise of automatic picking')
  }
  const zh = renderPanel({ lang: 'zh', state: done(EMPTY) })
  assert.equal(zh.t('core.empty'), NONE)
  assert.equal(zh.t('core.emptyIdentity'), NONE + RULE)
  const en = renderPanel({ lang: 'en', state: done(EMPTY) })
  assert.ok(en.t('core.emptyIdentity').includes('identity'))
  assert.ok(!en.t('core.empty').includes('identity'))
})

test('model/core emptyKey: the longer text only for the rule identity', () => {
  assert.equal(core.emptyKey({ rule: 'identity' }), 'core.emptyIdentity')
  for (const answer of [{ rule: 'none' }, {}, null, undefined, { rule: 'x' }]) assert.equal(core.emptyKey(answer), 'core.empty')
})

test('CorePanel: each button sends the mark of its row: none for one added or left out or taken out, remove for one picked by a rule', () => {
  const { tree, calls } = renderPanel({ state: done(ANSWER) })
  for (const row of rowsIn(tree)) buttonsOf(row)[0].props.onClick()
  assert.deepEqual(calls.marks.map((call) => [call.body.id, call.body.mark]), [['r-1', 'remove'], ['a-1', 'none'], ['l-1', 'none'], ['x-1', 'none'], ['x-2', 'none']])
  assert.deepEqual(plain(calls.marks[0]), { key: core.keyOf('memories', 'r-1'), body: { source: 'memories', id: 'r-1', mark: 'remove' } })
})

test('CorePanel: while a request for a row runs, that row’s button is off and the others are not', () => {
  const state = done(ANSWER, { busy: { [core.keyOf('memories', 'a-1')]: true } })
  const { tree } = renderPanel({ state })
  assert.deepEqual(rowsIn(tree).map((row) => buttonsOf(row)[0].props.disabled), [undefined, true, undefined, undefined, undefined])
})

test('CorePanel: a failed change shows a line under its row, in words for unknown and for the rest', () => {
  for (const lang of LANGS) {
    const state = done(ANSWER, { errors: { [core.keyOf('memories', 'r-1')]: 'unknown', [core.keyOf('memories', 'l-1')]: 'failed' } })
    const { tree, t } = renderPanel({ lang, state })
    const rows = rowsIn(tree)
    const lines = rows.map((row) => withClass(row, 'fmg-row__error').map(textOf))
    assert.deepEqual(lines, [[t('core.rowUnknown')], [], [t('core.rowFailed')], [], []])
    assert.equal(withRole(rows[0], 'alert').length, 1)
  }
  const zh = renderPanel({ lang: 'zh', state: done(ANSWER) })
  assert.equal(zh.t('core.rowUnknown'), '这条记忆已经不在了')
})

test('the texts: both languages say the same thing with the same placeholders, and every key a module asks for is there', () => {
  const dict = plain(shared.internals.dictionaries())
  const keys = Object.keys(dict.en).filter((key) => key.startsWith('core.'))
  assert.ok(keys.length >= 20)
  assert.deepEqual(Object.keys(dict.zh).filter((key) => key.startsWith('core.')).sort(), keys.slice().sort())
  for (const key of keys) {
    assert.deepEqual([...dict.zh[key].matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort(), [...dict.en[key].matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort(), `${key}: placeholders`)
    for (const lang of LANGS) assert.ok(!/—|–/.test(dict[lang][key]), `${lang} ${key}: no dash in running text`)
  }
  assert.equal(dict.zh['core.takeOut'], '移出')
  assert.equal(dict.zh['core.restore'], '恢复')
  assert.equal(dict.zh['core.add'], '加入核心记忆')
  assert.equal(dict.zh['core.inCore'], '已在核心记忆里')
  assert.equal(dict.zh['core.how.added'], '你加的')
  assert.equal(dict.zh['core.how.rule'], '自动选的')
  assert.equal(dict.zh['core.summary'], '今天 {count} 条，共 {characters} / {budget} 字')
})

// ------------------------------------------------------------------ the trial: "add to core memory"

const found = (id, outcome, extra = {}) => ({ source: 'memories', id, found: 0.5, score: 0.5, outcome, stage: null, addedBy: null, ...extra })
const TRIAL = {
  ok: true,
  candidates: [
    found('t-1', 'delivered', { text: 'Drinks oolong in the morning' }),
    found('r-1', 'delivered', { text: 'Lives in Hangzhou' }),
    found('l-1', 'dropped', { stage: 'dedupe', text: 'Goes hiking every October' }),
    found('x-1', 'dropped', { stage: 'budget', text: 'Used to live in Ningbo' }),
    found('t-5', 'dropped', { stage: 'fill_text' }),
  ],
  more: 0, failed: 0, busy: 0, cut: false, limit: 5,
}

function renderTrial({ lang = 'en', state }) {
  const t = translatorFor(lang, shared)
  const loaded = load({ states: (init) => (init && typeof init === 'object' && 'state' in init && 'answer' in init ? { state: 'done', answer: TRIAL, code: null } : init) })
  const handed = state ? stateOf(state) : undefined
  const tree = expand(loaded.internals.TrialPanel({ t: translatorFor(lang, loaded), text: 'tea', onText() {}, core: handed }))
  return { tree, t, calls: handed && handed.calls }
}
const trialRows = (tree) => withClass(tree, 'fmg-trial__row')

test('trial rows keep their id and source', () => {
  const rows = plain(shared.internals.trial.rows(TRIAL))
  assert.deepEqual(rows.map((row) => [row.source, row.id]), TRIAL.candidates.map((c) => [c.source, c.id]))
  assert.deepEqual(plain(shared.internals.trial.rows({ candidates: [{ outcome: 'delivered' }] }))[0].id, '')
})

test('the trial: with a good core answer a row with a text offers the button, and one already in the core or left out of it says so', () => {
  for (const lang of LANGS) {
    const { tree, t } = renderTrial({ lang, state: done(ANSWER) })
    const rows = trialRows(tree)
    assert.equal(rows.length, 5)
    const actions = rows.map((row) => [buttonsOf(row).map(textOf), withClass(row, 'fmg-tag').map(textOf).filter((text) => text === t('core.inCore'))])
    assert.deepEqual(actions, [
      [[t('core.add')], []],
      [[], [t('core.inCore')]],
      [[], [t('core.inCore')]],
      [[t('core.add')], []],
      [[], []],
    ])
  }
})

test('the trial: no button without a good core answer (off, unsupported, failed, still reading) or without the core state at all', () => {
  const states = [failed('off'), failed('unsupported'), failed('failed'), failed('unavailable'), { phase: 'loading', answer: null, code: null, busy: {}, errors: {} }, { phase: 'idle', answer: null, code: null, busy: {}, errors: {} }]
  for (const state of states) {
    const { tree, t } = renderTrial({ state })
    assert.equal(buttonsOf(tree).filter((button) => textOf(button) === t('core.add')).length, 0, state.phase + ' ' + state.code)
    assert.ok(!textOf(tree).includes(t('core.inCore')))
  }
  const bare = renderTrial({})
  assert.equal(buttonsOf(bare.tree).filter((button) => textOf(button) === bare.t('core.add')).length, 0)
  assert.equal(trialRows(bare.tree).length, 5, 'the rows are drawn as before')
})

test('the trial: the button sends add for its row, is off while that row is busy, and shows the line of a failed add under the row', () => {
  const key = core.keyOf('memories', 't-1')
  const { tree, calls, t } = renderTrial({ state: done(ANSWER, { busy: { [key]: true }, errors: { [core.keyOf('memories', 'x-1')]: 'unknown' } }) })
  const rows = trialRows(tree)
  assert.equal(buttonsOf(rows[0])[0].props.disabled, true)
  assert.equal(buttonsOf(rows[3])[0].props.disabled, undefined)
  buttonsOf(rows[3])[0].props.onClick()
  assert.deepEqual(plain(calls.marks), [{ key: core.keyOf('memories', 'x-1'), body: { source: 'memories', id: 'x-1', mark: 'add' } }])
  assert.deepEqual(rows.map((row) => withClass(row, 'fmg-row__error').map(textOf)), [[], [], [], [t('core.rowUnknown')], []])
})

test('the trial: the intro says a trial changes nothing, and that adding to core memory is a separate step', () => {
  const dict = plain(shared.internals.dictionaries())
  assert.ok(/changes nothing and does not count as a use/.test(dict.en['trial.intro']))
  assert.ok(/separate step/.test(dict.en['trial.intro']))
  assert.ok(dict.zh['trial.intro'].includes('不会改动任何记忆') && dict.zh['trial.intro'].includes('不算作一次使用'))
  assert.ok(dict.zh['trial.intro'].includes('加入核心记忆'))
  assert.ok(dict.en['trial.intro'].includes('Add to core memory'))
})

// ------------------------------------------------------------------ inside the page

const formState = () => ({ status: 'ready', value: { modules: { autoRecall: true }, advanced: { recallLimit: 5 }, external: { url: '' } }, base: {}, user: {}, revision: 1, writable: true })

function renderPage({ tab = 'retrieval', lang = 'en', coreState } = {}) {
  const loaded = load({
    states: (init) => {
      if (init === 'overview') return tab
      if (coreState && init && typeof init === 'object' && 'phase' in init && 'busy' in init) return coreState
      return init
    },
  })
  const t = translatorFor(lang, loaded)
  const props = { view: 'page', t, form: { state: formState(), mutate: async () => true }, fetch: async () => ({ ok: false, status: 503 }) }
  return { tree: expand(loaded.internals.SettingsPage(props)), t }
}

test('the page: the section of core memory holds the switch and then the panel, and the panel is on the Retrieval tab only', () => {
  for (const lang of LANGS) {
    const { tree, t } = renderPage({ lang, coreState: done(ANSWER) })
    const section = findAll(tree, (n) => n.type === 'section' && n.props['aria-label'] === (lang === 'zh' ? '核心记忆' : 'Core memory'))[0]
    assert.ok(section, 'the section is there')
    const kinds = section.props.children.flat(Infinity).filter(Boolean)
    const switches = findAll(section, (n) => n.props.role === 'switch')
    assert.equal(switches.length, 2, 'core memory, then pick by type too')
    assert.equal(withClass(section, 'fmg-core').length, 1)
    assert.ok(kinds.length >= 3)
    const order = findAll(section, (n) => n.props.role === 'switch' || (typeof n.props.className === 'string' && n.props.className.split(' ').includes('fmg-core')))
    assert.deepEqual(order.map((n) => n.props.role || 'panel'), ['switch', 'switch', 'panel'], 'the switch rows come first')
    assert.ok(textOf(section).includes(t('core.summary', { count: 2, characters: 45, budget: 800 })))
    assert.equal(withClass(tree, 'fmg-core__row').length, 5)
    // The trial's rows share the state: the same answer decides its buttons.
    assert.ok(withClass(tree, 'fmg-core').length === 1)
  }
  for (const tab of ['overview', 'features', 'advanced', 'changelog', 'feedback']) assert.equal(withClass(renderPage({ tab }).tree, 'fmg-core').length, 0, tab)
})

test('the page: the panel and the trial are given the one core state that the page keeps, and the layout names the panel', () => {
  const page = fs.readFileSync(new URL('../client/src/view/page.cjs', import.meta.url), 'utf8')
  assert.ok(page.includes("useCore(fetchImpl, tab === 'retrieval' || tab === 'memories')"), 'read when the Retrieval or the Memories tab is shown')
  assert.ok(page.includes('core: h(CorePanel, { t, core })'))
  assert.ok(page.includes('fetch: fetchImpl, text: trial.text, result: trial.result, core,'))
  assert.ok(page.includes('core.refreshSoon()'), 'read again after a save, which restarts the gateway')
  const section = plain(shared.internals.TABS.find((tab) => tab.id === 'retrieval').sections.find((s) => s.id === 'core'))
  assert.equal(section.panel, 'core')
  assert.deepEqual(section.fields, ['advanced.coreMemory', 'advanced.coreAutoPick'])
})

test('the page: with the panel in place the first state of a page that has not read yet says it is reading', () => {
  const { tree, t } = renderPage()
  assert.equal(withClass(tree, 'fmg-core').length, 1)
  assert.ok(textOf(withClass(tree, 'fmg-core')[0]).includes(t('core.loading')))
})

// ------------------------------------------------------------------ the preview's made-up answers

test('the preview has the seven modes, and each answer is one the panel can draw, in both languages', () => {
  assert.deepEqual(CORE_MODES, ['off', 'empty', 'some', 'leftout', 'own', 'unsupported', 'failed'])
  assert.deepEqual(coreFor('off').body, { ok: false, code: 'off' })
  assert.deepEqual(coreFor('unsupported').body, { ok: false, code: 'unsupported' })
  assert.deepEqual(coreFor('failed').body, { ok: false, code: 'failed' })
  assert.equal(coreFor('failed').status, 200, 'a failed read is the route’s own answer, not an HTTP error')
  const empty = coreFor('empty').body
  assert.equal(empty.rule, 'none')
  assert.equal(core.isEmpty(empty), true)
  const some = coreFor('some').body
  assert.equal(some.rule, 'identity')
  assert.equal(coreFor('leftout').body.rule, 'identity')
  const rows = core.rows(some)
  assert.deepEqual([rows.core.filter((r) => r.how === 'rule').length, rows.core.filter((r) => r.how === 'added').length], [3, 2])
  assert.deepEqual([rows.removed.filter((r) => r.text !== null).length, rows.removed.filter((r) => r.text === null).length], [1, 1])
  assert.equal(rows.leftOut.length, 0)
  assert.equal(some.characters, rows.core.reduce((sum, row) => sum + Array.from(row.text).length, 0))
  const left = coreFor('leftout').body
  assert.ok(core.rows(left).leftOut.length >= 1)
  assert.ok(left.characters <= left.budget)
  const own = coreFor('own').body
  assert.equal(own.rule, 'none')
  const ownRows = core.rows(own)
  assert.ok(ownRows.core.length >= 1 && ownRows.core.every((r) => r.how === 'added'), 'only rows the owner added')
  assert.deepEqual([ownRows.leftOut.length, ownRows.removed.length], [0, 0])
  assert.equal(own.characters, ownRows.core.reduce((sum, row) => sum + Array.from(row.text).length, 0))
  assert.equal(coreFor('anything else').body.ok, true, 'some is the default')
  // One memory of the preview's trial answer is in the core, so that the "already in" tag can be seen.
  const trialIds = new Set(plain(shared.internals.trial.rows(trialFor('found').body)).map((row) => row.id))
  assert.ok(rows.core.some((row) => trialIds.has(row.id)))
  for (const lang of LANGS) {
    for (const mode of CORE_MODES) {
      const body = coreFor(mode).body
      const state = body.ok ? done(body) : failed(body.code)
      const { tree } = renderPanel({ lang, state })
      assert.ok(!/undefined|\[object Object\]|NaN|null/.test(textOf(tree)), `${lang} ${mode}`)
      assert.ok(textOf(tree).length > 0)
    }
  }
})

test('the preview page offers every mode in its toolbar and passes the choice on to the routes', () => {
  const page = fs.readFileSync(new URL('../scripts/preview/page.js', import.meta.url), 'utf8')
  const toolbar = page.split('\n').find((line) => line.includes("control('core'"))
  assert.ok(toolbar, 'a control named core')
  for (const mode of CORE_MODES) assert.ok(toolbar.includes(`['${mode}',`), mode)
  assert.ok(page.includes("'&core=' + encodeURIComponent(coreMode)"))
  const server = fs.readFileSync(new URL('../scripts/preview-client.mjs', import.meta.url), 'utf8')
  assert.ok(server.includes("'/feiyu-memgate/core'"))
})

test('the preview keeps the owner’s marks while it runs: a mark moves a memory between the lists, and a memory that is not there is unknown', () => {
  const marks = {}
  const before = core.rows(coreFor('some', marks).body)
  const rule = before.core.find((row) => row.how === 'rule')
  const added = before.core.find((row) => row.how === 'added')
  const out = before.removed.find((row) => row.text !== null)
  const ghost = before.removed.find((row) => row.text === null)
  marks[rule.id] = 'remove'
  let rows = core.rows(coreFor('some', marks).body)
  assert.ok(!rows.core.some((row) => row.id === rule.id) && rows.removed.some((row) => row.id === rule.id), 'a rule-picked memory taken out moves to the removed ones')
  marks[added.id] = 'none'
  rows = core.rows(coreFor('some', marks).body)
  assert.ok(![...rows.core, ...rows.removed].some((row) => row.id === added.id), 'an added memory taken out is gone from the page')
  marks[out.id] = 'none'
  marks[ghost.id] = 'none'
  rows = core.rows(coreFor('some', marks).body)
  assert.ok(rows.core.some((row) => row.id === out.id), 'a restored one is back in the core')
  assert.ok(!rows.removed.some((row) => row.id === ghost.id), 'a memory that is gone is cleared')
  marks['m-12'] = 'add'
  rows = core.rows(coreFor('some', marks).body)
  assert.ok(rows.core.some((row) => row.id === 'm-12' && row.how === 'added'), 'a memory of the trial can be added')
  assert.equal(coreFor('some', {}).body.core.length, 5, 'the marks belong to the caller: no state is kept inside')
  // The preview server records a mark through applyCoreMark: a known memory is taken, an unknown one is refused.
  const kept = {}
  assert.deepEqual(applyCoreMark(kept, { source: 'memories', id: 'm-12', mark: 'add' }), { status: 200, body: { ok: true, changed: 1 } })
  assert.deepEqual(kept, { 'm-12': 'add' })
  assert.deepEqual(applyCoreMark(kept, { source: 'memories', id: 'nope', mark: 'add' }), { status: 200, body: { ok: false, code: 'unknown' } })
  assert.deepEqual(kept, { 'm-12': 'add' }, 'an unknown memory changes nothing')
  assert.equal(applyCoreMark(kept, { source: 'memories', id: 'm-12', mark: 'bogus' }).status, 400)
})
