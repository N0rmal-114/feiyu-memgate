// The made-up answers of the page preview (scripts/preview/scenarios.mjs) against the page's own pure
// parts and components: every scenario can be summarised and drawn, the model list of each goes through
// the model rows, and the settings the preview starts with are real settings with valid values. The
// preview server is not started here.
import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import { MEMORIES_MODES, SCENARIOS, USER_SETTINGS, memoriesFor, modelsFor } from '../scripts/preview/scenarios.mjs'
import { expand, findAll, load, plain, textOf, translator, withClass } from './helpers/client-harness.js'

const shared = load()
const I = shared.internals
const DICT = plain(I.dictionaries())
const LANGS = ['en', 'zh']
const tr = (lang) => translator(DICT[lang])

// A text that shows a hole in the data: an undefined, a null or an object turned into text.
const clean = (text, what) => {
  assert.ok(text.length > 0, `${what}: empty`)
  assert.ok(!/undefined|\[object Object\]|NaN|null/.test(text), `${what}: ${text.match(/.{0,30}(undefined|\[object Object\]|NaN|null).{0,30}/)}`)
}

const objectScenarios = Object.entries(SCENARIOS).filter(([, scenario]) => scenario.status && typeof scenario.status === 'object')

test('the preview has scenarios, each with a label, and its status is an object or an HTTP error number', () => {
  assert.ok(Object.keys(SCENARIOS).length >= 8)
  assert.ok('ready-local' in SCENARIOS, 'the default scenario of the preview page')
  for (const [name, scenario] of Object.entries(SCENARIOS)) {
    assert.ok(typeof scenario.label === 'string' && scenario.label.trim(), name)
    assert.ok(typeof scenario.status === 'number' ? scenario.status >= 400 : scenario.status && typeof scenario.status === 'object', name)
  }
  assert.ok(objectScenarios.length >= 7)
  assert.ok(Object.values(SCENARIOS).some((scenario) => typeof scenario.status === 'number'), 'a scenario for a route that does not answer')
})

test('every scenario’s status can be summarised: a mood of the page, and keys both dictionaries have', () => {
  const moods = new Set()
  for (const [name, scenario] of objectScenarios) {
    const summary = plain(I.summarise(scenario.status, null, false))
    moods.add(summary.mood)
    assert.ok(['ready', 'busy', 'asleep', 'trouble'].includes(summary.mood), name)
    for (const lang of LANGS) {
      for (const part of [summary.headline, summary.line, ...summary.facts]) {
        const text = tr(lang)(part.key, part.params)
        assert.notEqual(text, part.key, `${name} ${lang}: no text for ${part.key}`)
        clean(text, `${name} ${lang} ${part.key}`)
        assert.ok(!text.includes('{'), `${name} ${lang}: a parameter of ${part.key} is missing: ${text}`)
      }
    }
  }
  assert.equal(moods.size, 4, `the scenarios together show every mood, not just ${[...moods]}`)
  for (const [name, scenario] of Object.entries(SCENARIOS).filter(([, s]) => typeof s.status === 'number')) {
    const summary = plain(I.summarise(null, `HTTP ${scenario.status}`, false))
    assert.equal(summary.mood, 'trouble', name)
    assert.equal(tr('en')(summary.line.key, summary.line.params).includes(`HTTP ${scenario.status}`), true)
  }
})

test('every scenario’s status gives rows of text, a hero and an overview tab, in both languages, without a hole in the text', () => {
  for (const [name, scenario] of objectScenarios) {
    for (const lang of LANGS) {
      const t = tr(lang)
      const rows = plain(I.statusRows(scenario.status, t))
      assert.ok(rows.length >= 3, name)
      for (const [label, value] of rows) {
        clean(label, `${name} ${lang} label`)
        clean(String(value), `${name} ${lang} ${label}`)
      }
      const summary = I.summarise(scenario.status, null, false)
      const hero = expand(I.Hero({ t, summary }))
      clean(textOf(hero), `${name} ${lang} hero`)
      const [img] = findAll(hero, (n) => n.type === 'img')
      assert.equal(img.props.src, `feiyu-memgate/art/mascot-${summary.mood}.webp`)
      const overview = expand(I.OverviewTab({ t, status: { data: scenario.status, loading: false, error: null, refresh() {} } }))
      clean(textOf(overview), `${name} ${lang} overview`)
      assert.equal(findAll(overview, (n) => n.type === 'dl').length, 1, name)
    }
  }
  // The status route that does not answer: the hero and the overview say so.
  for (const lang of LANGS) {
    const t = tr(lang)
    const summary = I.summarise(null, 'HTTP 503', false)
    clean(textOf(expand(I.Hero({ t, summary }))), `offline ${lang}`)
    const overview = expand(I.OverviewTab({ t, status: { data: null, loading: false, error: 'HTTP 503', refresh() {} } }))
    clean(textOf(overview), `offline overview ${lang}`)
  }
})

test('the secrets the status of a scenario names are settings of the page that really are secrets', () => {
  for (const [name, scenario] of objectScenarios) {
    for (const key of Object.keys(scenario.status.secrets || {})) {
      assert.ok(I.INDEX[key] && I.INDEX[key].secret === true, `${name}: ${key}`)
      assert.equal(typeof scenario.status.secrets[key], 'boolean')
    }
  }
})

// The model panel with the hooks' state chosen: the list a scenario gives.
function renderPanel(view, lang) {
  const loaded = load({ states: (init) => (init && typeof init === 'object' && 'view' in init && 'error' in init ? { view, error: null } : init) })
  return expand({ type: loaded.internals.ModelsPanel, props: { t: tr(lang), lang, fetch: async () => ({ ok: false }), children: [] } })
}

test('modelsFor(name) renders through ModelsPanel and its ModelRow for every scenario, with a row per model', () => {
  for (const name of Object.keys(SCENARIOS)) {
    const view = modelsFor(name)
    assert.ok(view.models.length >= 3, name)
    assert.equal(new Set(view.models.map((model) => model.id)).size, view.models.length, `${name}: model ids are unique`)
    for (const lang of LANGS) {
      const tree = renderPanel(view, lang)
      clean(textOf(tree), `${name} ${lang} models`)
      assert.equal(withClass(tree, 'fmg-model').length, view.models.length, name)
      for (const model of view.models) {
        const row = expand({ type: I.ModelRow, props: { t: tr(lang), lang, model, view, accepted: false, pending: false, onAccept() {}, onAction() {}, children: [] } })
        clean(textOf(row), `${name} ${lang} ${model.id}`)
        assert.ok(textOf(row).includes(model.id))
      }
      // Every id the panel makes starts with the page prefix and none repeats.
      const ids = findAll(tree, (n) => n.props.id !== undefined).map((n) => n.props.id)
      for (const id of ids) assert.match(id, /^feiyu-memgate-/)
      assert.equal(new Set(ids).size, ids.length)
    }
  }
})

test('the model lists together show an active model, a download under way, a licence to accept and a problem', () => {
  const states = new Set()
  let licence = false
  let problem = false
  let progress = false
  for (const name of Object.keys(SCENARIOS)) {
    const view = modelsFor(name)
    for (const model of view.models) {
      states.add(model.state)
      if (model.requiresAcceptance && model.state === 'absent') licence = true
    }
    if (view.python && view.python.problem) problem = true
    if (findAll(renderPanel(view, 'en'), (n) => n.props.role === 'progressbar').length) progress = true
  }
  assert.ok(states.has('active') && states.has('installed') && states.has('absent') && states.has('downloading'), [...states].join())
  assert.ok(licence && problem && progress)
  // The panel shows the problem the host half would give, in the language asked for.
  const view = modelsFor('no-python')
  assert.ok(textOf(renderPanel(view, 'zh')).includes(view.python.problem.todo.zh))
  assert.ok(textOf(renderPanel(view, 'en')).includes(view.python.problem.todo.en))
})

test('USER_SETTINGS only names settings that exist, with values their fields accept', () => {
  let count = 0
  for (const [group, values] of Object.entries(USER_SETTINGS)) {
    for (const [key, value] of Object.entries(values)) {
      const field = I.INDEX[`${group}.${key}`]
      assert.ok(field, `${group}.${key} is not a setting`)
      assert.ok(!field.secret, 'the preview keeps no secret')
      if (field.kind === 'boolean') assert.equal(typeof value, 'boolean', field.key)
      else if (field.kind === 'integer') {
        assert.ok(Number.isInteger(value) && value >= field.min && value <= field.max, `${field.key}=${value}`)
        assert.ok(I.checkText(field, String(value)))
      } else if (field.kind === 'choice') assert.ok(field.options.some((option) => option.value === value), `${field.key}=${value}`)
      else {
        assert.equal(typeof value, 'string')
        assert.ok(I.checkText(field, value))
      }
      count += 1
    }
  }
  assert.ok(count >= 2)
})

test('the preview’s starting settings show as changed rows and open the sub-rows of their switch', () => {
  const state = { status: 'ready', value: plain(USER_SETTINGS), base: {}, user: plain(USER_SETTINGS), revision: 1, writable: true }
  const tabs = I.pageView(state, {}, null)
  const rows = tabs.flatMap((tab) => tab.sections.flatMap((section) => section.rows))
  const changed = plain(rows.filter((row) => row.view.overridden).map((row) => row.view.k).sort())
  assert.deepEqual(changed, Object.entries(USER_SETTINGS).flatMap(([group, values]) => Object.keys(values).map((key) => `${group}.${key}`)).sort())
  const shown = (k) => rows.find((row) => row.view.k === k).shown
  if (USER_SETTINGS.advanced.afterthought) assert.equal(shown('advanced.afterthoughtMax'), true, 'a sub-row visible in the preview')
  assert.equal(shown('advanced.poolSize'), false, 'and one that is not')
  assert.equal(tabs.reduce((sum, tab) => sum + tab.invalid, 0), 0)
})

// ------------------------------------------------------------------ the Memories tab in the preview

const listFor = (mode, body = {}, kept = { cues: {} }) => memoriesFor(mode, { action: 'list', ...body }, kept)

test('the preview has the eight memories modes, and the three that cannot list answer a code for every action with HTTP 200', () => {
  assert.deepEqual(MEMORIES_MODES, ['some', 'several', 'few', 'empty', 'unsupported', 'unavailable', 'failed', 'savefails'])
  for (const mode of ['unsupported', 'unavailable', 'failed']) {
    for (const body of [{ action: 'list' }, { action: 'get', source: 'memories', id: 'm-001' }, { action: 'cues', source: 'memories', id: 'm-001', cues: [] }]) {
      assert.deepEqual(memoriesFor(mode, body, { cues: {} }), { status: 200, body: { ok: false, code: mode } }, `${mode} ${body.action}`)
    }
  }
  assert.equal(listFor('anything else').body.ok, true, 'some is the default')
  assert.deepEqual(memoriesFor('some', null, { cues: {} }).status, 400)
  assert.deepEqual(memoriesFor('some', { action: 'delete' }, { cues: {} }), { status: 400, body: { code: 'bad-request' } })
})

test('the preview’s list pages like the gateway: twenty to a page, newest first, the whole count, and a text cut at 300 characters with its length', () => {
  const first = listFor('some').body
  assert.equal(first.ok, true)
  assert.ok(first.total >= 45, String(first.total))
  assert.equal(first.memories.length, 20)
  assert.equal(first.offset, 0)
  const dates = first.memories.map((m) => m.date).filter(Boolean)
  assert.deepEqual(dates, [...dates].sort().reverse(), 'newest first')
  const seen = new Set()
  for (let offset = 0; offset < first.total; offset += 20) {
    const page = listFor('some', { offset }).body
    assert.equal(page.offset, offset)
    assert.equal(page.memories.length, Math.min(20, first.total - offset))
    for (const m of page.memories) { assert.ok(!seen.has(m.id), m.id); seen.add(m.id) }
  }
  assert.equal(seen.size, first.total)
  assert.deepEqual(listFor('some', { limit: 5 }).body.memories.length, 5)
  const all = [...seen].map((id) => memoriesFor('some', { action: 'get', source: 'memories', id }, { cues: {} }).body.memory)
  const cutRows = [...seen].flatMap((id) => listFor('some', { limit: 50 }).body.memories.filter((m) => m.id === id))
  assert.ok(cutRows.some((m) => m.cut === true), 'a cut memory to see')
  for (const m of cutRows) {
    const whole = all.find((w) => w.id === m.id)
    assert.equal(m.length, Array.from(whole.text).length)
    assert.equal(m.cut === true, m.length > 300)
    assert.equal(m.text, Array.from(whole.text).slice(0, 300).join(''))
    assert.ok(m.cut ? Array.from(whole.text).length > 300 : whole.text === m.text)
    assert.ok(m.cut || !('cut' in m) || m.cut === false)
  }
  assert.ok(cutRows.some((m) => Array.isArray(m.cues) && m.cues.length > 0), 'a memory with cues to see')
  assert.ok(cutRows.some((m) => m.fields && m.fields.kind && m.fields.event_date), 'a memory with a type and an event date to see')
  assert.ok(cutRows.some((m) => !m.date), 'a memory with no date, last in the order')
  assert.equal(first.stores.length, 1)
  assert.deepEqual(first.stores[0], { source: 'memories', count: first.total, listable: true, cues: true })
})

test('the preview’s search is a case-folded substring of the text or a cue, and the count is of what matched', () => {
  const found = listFor('some', { query: '  乌龙 ' }).body
  assert.ok(found.total >= 1 && found.total < listFor('some').body.total)
  for (const m of found.memories) assert.ok(m.text.includes('乌龙') || (m.cues || []).some((cue) => cue.includes('乌龙')), m.id)
  const viaCue = listFor('some', { query: '煤球' }).body
  assert.ok(viaCue.total >= 1)
  assert.equal(listFor('some', { query: 'zzzz-nothing-like-this' }).body.total, 0)
  assert.deepEqual(listFor('some', { query: 'zzzz-nothing-like-this' }).body.memories, [])
  const upper = listFor('some', { query: 'TEA' }).body
  const lower = listFor('some', { query: 'tea' }).body
  assert.equal(upper.total, lower.total, 'case does not matter')
  assert.equal(listFor('some', { query: found.memories[0].text.slice(0, 4), offset: 0 }).body.stores[0].count, listFor('some').body.total, 'the count of a store ignores the search')
})

test('the preview’s stores: several modes list two, the second keeps no cues and cannot be listed in full; a source choice narrows the list', () => {
  const several = listFor('several').body
  assert.equal(several.stores.length, 2)
  assert.deepEqual(several.stores.map((s) => [s.source, s.listable, s.cues]), [['memories', true, true], ['archive', true, false]])
  assert.equal(several.total, several.stores.reduce((sum, s) => sum + s.count, 0))
  const archive = listFor('several', { source: 'archive' }).body
  assert.ok(archive.total >= 1)
  for (const m of archive.memories) assert.equal(m.source, 'archive')
  assert.equal(archive.stores.length, 2, 'the stores are listed whatever the choice')
  assert.deepEqual(memoriesFor('several', { action: 'list', source: 'nowhere' }, { cues: {} }), { status: 200, body: { ok: false, code: 'failed' } })
  assert.equal(listFor('few').body.total, 3)
  assert.equal(listFor('few').body.memories.length, 3)
  assert.deepEqual(listFor('empty').body, { ok: true, memories: [], total: 0, offset: 0, stores: [{ source: 'memories', count: 0, listable: true, cues: true }] })
})

test('the preview’s get gives the whole text, and a memory that is not there is unknown', () => {
  const kept = { cues: {} }
  const long = listFor('some', { limit: 50 }).body.memories.find((m) => m.cut)
  const got = memoriesFor('some', { action: 'get', source: 'memories', id: long.id }, kept)
  assert.equal(got.status, 200)
  assert.equal(got.body.ok, true)
  assert.ok(Array.from(got.body.memory.text).length > 300)
  assert.equal(got.body.memory.length, long.length)
  assert.ok(!('cut' in got.body.memory))
  assert.deepEqual(memoriesFor('some', { action: 'get', source: 'memories', id: 'nope' }, kept), { status: 200, body: { ok: false, code: 'unknown' } })
  assert.deepEqual(memoriesFor('some', { action: 'get', source: 'memories' }, kept).status, 400)
})

test('the preview keeps the cues it is given while it runs: the list and the memory show them, an empty list removes them, a store without cues cannot, a bad list is refused', () => {
  const kept = { cues: {} }
  const row = listFor('some', { limit: 50 }, kept).body.memories.find((m) => !m.cues)
  const set = (cues, extra = {}) => memoriesFor('some', { action: 'cues', source: 'memories', id: row.id, cues, ...extra }, kept)
  assert.deepEqual(set(['  下雨天 ', '忘带伞', '下雨天']), { status: 200, body: { ok: true, cues: ['下雨天', '忘带伞'] } })
  assert.deepEqual(listFor('some', { limit: 50 }, kept).body.memories.find((m) => m.id === row.id).cues, ['下雨天', '忘带伞'])
  assert.deepEqual(memoriesFor('some', { action: 'get', source: 'memories', id: row.id }, kept).body.memory.cues, ['下雨天', '忘带伞'])
  assert.equal(listFor('some', { query: '忘带伞' }, kept).body.total, 1, 'and a search finds it by them')
  assert.deepEqual(set([]), { status: 200, body: { ok: true, cues: [] } })
  assert.ok(!('cues' in listFor('some', { limit: 50 }, kept).body.memories.find((m) => m.id === row.id)))
  assert.deepEqual(set(['a'], { id: 'nope' }), { status: 200, body: { ok: false, code: 'unknown' } })
  const before = JSON.stringify(kept)
  for (const bad of [null, 'a', ['a', 'b', 'c', 'd', 'e', 'f', 'g'], [5], [''], ['x'.repeat(61)], ['two\nlines']]) assert.equal(set(bad).status, 400, JSON.stringify(bad))
  assert.equal(JSON.stringify(kept), before, 'a refused list changes nothing')
  const archived = listFor('several', { source: 'archive' }).body.memories[0]
  assert.deepEqual(memoriesFor('several', { action: 'cues', source: 'archive', id: archived.id, cues: ['a'] }, { cues: {} }), { status: 200, body: { ok: false, code: 'cannot' } })
  assert.deepEqual(memoriesFor('savefails', { action: 'cues', source: 'memories', id: row.id, cues: ['a'] }, { cues: {} }), { status: 200, body: { ok: false, code: 'failed' } })
  assert.equal(listFor('savefails').body.ok, true, 'savefails lists and reads as usual')
  assert.deepEqual(kept.cues, { [row.id]: [] }, 'the cues belong to the caller: an emptied memory is kept as having none')
})

test('every memories mode’s answers can be drawn by the tab in both languages without a hole in the text', () => {
  const done = (answer, extra = {}) => ({ phase: 'done', answer, code: null, text: '', query: '', source: null, offset: answer.offset, open: null, detail: { phase: 'idle', memory: null, code: null }, edit: { cues: [], input: '' }, save: { phase: 'idle', code: null }, ...extra })
  const noop = () => {}
  const handlers = { setText: noop, search: noop, clear: noop, setSource: noop, goTo: noop, reload: noop, toggle: noop, setInput: noop, add: noop, remove: noop, revert: noop, saveCues: noop }
  for (const lang of LANGS) {
    for (const mode of MEMORIES_MODES) {
      const answer = listFor(mode).body
      const state = answer.ok ? done(answer) : { ...done({ offset: 0 }), phase: 'failed', answer: null, code: answer.code }
      const tree = expand(I.MemoriesTab({ t: tr(lang), memories: { ...state, ...handlers }, core: undefined }))
      clean(textOf(tree), `${lang} ${mode}`)
      if (answer.ok && answer.memories.length) {
        assert.equal(withClass(tree, 'fmg-mem').length, answer.memories.length, `${lang} ${mode}`)
        // And one memory opened with its whole text and its cues.
        const row = I.memories.rows(answer)[0]
        const whole = memoriesFor(mode, { action: 'get', source: row.source, id: row.id }, { cues: {} }).body.memory
        const opened = done(answer, { open: { key: row.key, source: row.source, id: row.id }, detail: { phase: 'done', memory: whole, code: null }, edit: { cues: whole.cues || [], input: '' } })
        clean(textOf(expand(I.MemoriesTab({ t: tr(lang), memories: { ...opened, ...handlers }, core: undefined }))), `${lang} ${mode} open`)
      }
    }
  }
})

test('the preview page offers every memories mode in its toolbar, passes the choice on to the routes, and the server answers the route with canned data', () => {
  const page = fs.readFileSync(new URL('../scripts/preview/page.js', import.meta.url), 'utf8')
  const toolbar = page.split('\n').find((line) => line.includes("control('memories'"))
  assert.ok(toolbar, 'a control named memories')
  for (const mode of MEMORIES_MODES) assert.ok(toolbar.includes(`['${mode}',`), mode)
  assert.ok(page.includes("'&memories=' + encodeURIComponent(memoriesMode)"))
  const server = fs.readFileSync(new URL('../scripts/preview-client.mjs', import.meta.url), 'utf8')
  assert.ok(server.includes("'/feiyu-memgate/memories'"))
  assert.ok(server.includes('memoriesFor('))
})

test('the preview has one replaced memory on its first page, and taking the mark off is kept while the server runs, like the cues', () => {
  const kept = { cues: {} }
  const marked = listFor('some', { limit: 50 }, kept).body.memories.filter((m) => m.fields && m.fields.superseded_by)
  assert.equal(marked.length, 1, 'exactly one memory shows the tag')
  assert.ok(listFor('some', {}, kept).body.memories.some((m) => m.id === marked[0].id), 'on the first page')
  const [row] = marked
  const newer = listFor('some', { limit: 50 }, kept).body.memories.find((m) => m.id === row.fields.superseded_by)
  assert.ok(newer, 'the memory that replaces it is in the list')
  assert.equal(memoriesFor('some', { action: 'get', source: 'memories', id: row.id }, kept).body.memory.fields.superseded_by, newer.id)
  const take = (extra = {}, mode = 'some') => memoriesFor(mode, { action: 'replaced', source: 'memories', id: row.id, by: null, ...extra }, kept)
  assert.deepEqual(take(), { status: 200, body: { ok: true, by: null } })
  const after = listFor('some', { limit: 50 }, kept).body.memories.find((m) => m.id === row.id)
  assert.ok(!after.fields || !('superseded_by' in after.fields))
  assert.equal(after.fields && after.fields.kind, row.fields.kind, 'the other fields stay')
  assert.ok(!(memoriesFor('some', { action: 'get', source: 'memories', id: row.id }, kept).body.memory.fields || {}).superseded_by)
  assert.deepEqual(take({ id: 'nope' }), { status: 200, body: { ok: false, code: 'unknown' } })
  const before = JSON.stringify(kept)
  for (const bad of [{ by: 'm-002' }, { by: '' }, { by: undefined }, { id: '' }, { source: '' }]) assert.equal(take(bad).status, 400, JSON.stringify(bad))
  assert.equal(JSON.stringify(kept), before, 'a refused request changes nothing')
  const archived = listFor('several', { source: 'archive' }).body.memories[0]
  assert.deepEqual(memoriesFor('several', { action: 'replaced', source: 'archive', id: archived.id, by: null }, { cues: {} }), { status: 200, body: { ok: false, code: 'cannot' } })
  assert.deepEqual(take({}, 'savefails'), { status: 200, body: { ok: false, code: 'failed' } }, 'savefails refuses this save too')
  for (const mode of ['unsupported', 'unavailable', 'failed']) assert.deepEqual(take({}, mode), { status: 200, body: { ok: false, code: mode } })
})
