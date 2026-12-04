// Made-up answers of the plugin's routes for the page preview (scripts/preview-client.mjs).
// Each scenario is one state a person can meet; none of the values comes from a real installation.

const PYTHON = { found: true, version: '3.12.4', source: 'python3', executable: '/usr/bin/python3' }

const base = (overrides = {}) => ({
  version: '0.0.0-preview',
  language: 'zh',
  runtime: { platform: 'linux', arch: 'x64', node: '22.19.0' },
  gateway: { mode: 'managed', state: 'running' },
  secrets: { 'external.token': false, 'retrieval.apiKey': false },
  python: PYTHON,
  retrieval: { setting: 'auto', active: 'keyword', hybrid: { setting: false, active: false } },
  store: { tier: 'keyword', type: 'sqlite', file: 'memories.db', count: 37 },
  embed: null,
  migration: null,
  relevance: { enabled: false, calls: 0, kept: 0, rejected: 0, skipped: {} },
  ...overrides,
})

const LOCAL = {
  retrieval: { setting: 'auto', active: 'local', hybrid: { setting: true, active: true } },
  store: { tier: 'local', type: 'embedding', file: 'memories-3f9a1c.json', keywordFile: 'memories-3f9a1c-keywords.db', count: 1284 },
  embed: { version: '0.1.0', state: 'ready', error: null, model: 'bge-m3', dimensions: 1024, parity: 'exact' },
}

/** name → { label, status } where status is the answer of the status route, or a number for an HTTP error. */
export const SCENARIOS = {
  'ready-local': { label: 'Working, local model with hybrid', status: base({ ...LOCAL, migration: { state: 'done', copied: 1284, total: 1284, refused: 0 }, relevance: { enabled: true, calls: 212, kept: 318, rejected: 590, skipped: { timeout: 3 } } }) },
  'ready-keyword': { label: 'Working, fresh install (keyword)', status: base() },
  starting: { label: 'Gateway starting', status: base({ gateway: { mode: 'managed', state: 'starting' }, store: { tier: 'keyword', type: 'sqlite', file: 'memories.db', count: null } }) },
  copying: { label: 'Copying memories into the vector store', status: base({ ...LOCAL, migration: { state: 'running', copied: 420, total: 1284, refused: 2 } }) },
  asleep: { label: 'Nothing switched on', status: base({ gateway: { mode: 'managed', state: 'unused' } }) },
  'no-python': { label: 'No Python found', status: base({ gateway: { mode: 'managed', state: 'idle' }, python: { found: false }, store: null }) },
  failed: { label: 'Gateway stopped after failures', status: base({ gateway: { mode: 'managed', state: 'failed' } }) },
  external: { label: 'External gateway', status: base({ gateway: { mode: 'external', state: 'configured', url: 'http://127.0.0.1:8080' }, python: null, store: null, retrieval: { setting: 'auto', active: null, hybrid: { setting: false, active: false } }, secrets: { 'external.token': true, 'retrieval.apiKey': false } }) },
  offline: { label: 'Status route does not answer', status: 503 },
}

const MIT = { name: 'MIT', url: 'https://opensource.org/license/mit' }
const model = (overrides) => ({
  tier: 'lightest', tierLabel: { en: 'lightest tier', zh: '最轻档' }, sizeBytes: 47886240, memoryMB: { loaded: 188, peak: 219 },
  languages: ['zh'], license: MIT, requiresAcceptance: null, status: 'verified', state: 'absent', percent: null,
  note: { en: 'Small and quick; Chinese only.', zh: '小而快，只支持中文。' }, ...overrides,
})

/** The model list that goes with a scenario (the answer of the models route). */
export function modelsFor(name) {
  const local = name === 'ready-local' || name === 'copying'
  const downloading = name === 'starting'
  const licence = { name: 'Example Model Licence', url: 'https://example.invalid/licence' }
  return {
    version: 1,
    addon: { package: 'dsh-feiyu-memgate-embed', state: local || downloading ? 'ready' : 'absent' },
    installer: { available: true },
    python: { found: name !== 'no-python', problem: name === 'no-python'
      ? { code: 'no-python', title: { en: 'No Python 3.11 or newer was found.', zh: '没有找到 Python 3.11 或更新的版本。' }, todo: { en: 'Install Python and press Refresh.', zh: '安装 Python 后点“刷新”。' } }
      : null },
    link: 'https://github.com/N0rmal-114/feiyu-memgate#部署档位',
    busy: downloading,
    chain: downloading
      ? { target: 'bge-m3', phase: 'model', percent: 42, installState: null, error: null }
      : { target: null, phase: 'idle', percent: null, installState: null, error: null },
    models: [
      model({ id: 'bge-small-zh-v1.5', state: local ? 'installed' : 'absent' }),
      model({
        id: 'bge-m3', tier: 'balanced', tierLabel: { en: 'balanced tier', zh: '均衡档' }, sizeBytes: 437778496, memoryMB: { loaded: 612, peak: 700 },
        languages: ['multilingual'], note: { en: 'Many languages; the model the measurements were made with.', zh: '多语言；实测数据用的就是它。' },
        state: local ? 'active' : downloading ? 'downloading' : 'absent', percent: downloading ? 42 : null,
      }),
      model({
        id: 'licensed-model-example', tier: 'top', tierLabel: { en: 'top tier', zh: '最高档' }, sizeBytes: 612429792, memoryMB: null,
        languages: ['multilingual'], license: licence, requiresAcceptance: licence, status: 'unverified',
        note: { en: 'Shown to preview a model whose licence must be accepted first.', zh: '用来预览“需要先同意许可”的模型。' },
      }),
    ],
  }
}

/** Settings the preview's form starts with, so that "changed" marks and open sub-rows can be seen. */
export const USER_SETTINGS = {
  advanced: { recallLimit: 7, afterthought: true },
  retrieval: { hybrid: true },
}

/** The trial modes of the preview (address option trial=): found, empty, unsupported, norecall, fails, excerpt. */
export const TRIAL_MODES = ['found', 'empty', 'unsupported', 'norecall', 'fails', 'excerpt']

const candidate = (id, outcome, found, score, extra = {}) => ({
  source: 'memories', id, found, score, outcome, stage: null, addedBy: null, ...extra,
})

/**
 * What the try route answers in a mode, as { status, body }. The memories are invented: tea, a cat, a
 * move to Hangzhou. The `found` answer shows every kind of row the panel draws.
 */
export function trialFor(mode) {
  if (mode === 'fails') return { status: 500, body: { code: 'preview' } }
  if (mode === 'unsupported') return { status: 200, body: { ok: false, code: 'unsupported' } }
  if (mode === 'norecall') return { status: 200, body: { ok: false, code: 'no-recall' } }
  const stages = ['min_score', 'relative_score', 'fill_text', 'dedupe', 'budget']
  if (mode === 'excerpt') {
    // Long memories delivered as one piece each (the gateway's results[].excerpt), next to a whole one and one left out.
    return {
      status: 200,
      body: {
        ok: true,
        stages,
        candidates: [
          candidate('m-90', 'delivered', 0.74, 0.74, { text: '去年冬天在西湖边住了三个月，每天早上沿着苏堤走一圈。', date: '2026-03-09', excerpt: { start: 2210, end: 2790, of: 4100 }, fields: { speaker: 'owner', origin: 'curated', kind: 'event' } }),
          candidate('m-91', 'delivered', 0.66, 0.66, { text: '搬家清单的第二部分：茶具、书和一盆绿萝。', excerpt: { start: 600, end: 1180, of: 1620 } }),
          candidate('m-07', 'delivered', 0.52, 0.52, { text: '下午偶尔换成龙井，觉得清爽一些。' }),
          candidate('m-92', 'dropped', 0.4, 0.4, { stage: 'budget', text: '一份很长的旅行记录，这次没有给出。', date: '2026-02-01' }),
        ],
        more: 1,
        failed: 0,
        busy: 0,
        cut: false,
        limit: 5,
      },
    }
  }
  if (mode === 'empty') return { status: 200, body: { ok: true, stages, candidates: [], more: 0, failed: 0, busy: 0, cut: false, limit: 5 } }
  return {
    status: 200,
    body: {
      ok: true,
      stages,
      candidates: [
        candidate('m-12', 'delivered', 0.71, 0.71, { text: '早上习惯喝一杯乌龙茶，不加糖。', date: '2026-11-01', fields: { speaker: 'owner', origin: 'said', kind: 'preference', channel: 'dsh', audience: 'owner' } }),
        candidate('m-31', 'delivered', 0.64, 0.58, { text: '上个月搬到了杭州，住在西湖附近。', date: '2026-10-20', fields: { speaker: 'owner', origin: 'tool', kind: 'event', event_date: '2026-10-20' } }),
        candidate('m-07', 'delivered', 0.52, 0.52, { text: '下午偶尔换成龙井，觉得清爽一些。', via: 'cue', fields: { origin: 'curated', kind: 'identity' } }),
        candidate('m-90', 'delivered', 0.5, 0.5, { text: '去年冬天在西湖边住了三个月，每天早上沿着苏堤走一圈。', date: '2026-03-09', excerpt: { start: 2210, end: 2790, of: 4100 } }),
        candidate('m-45', 'delivered', 0.47, 0.47, { text: '家里的黑猫叫煤球，喜欢睡在窗台上。', date: '2026-09-12', addedBy: 'linked', fields: { about: 'amy', origin: 'derived', kind: 'entity' } }),
        candidate('m-71', 'dropped', 0.55, 0.55, { stage: 'fill_text' }),
        candidate('m-50', 'dropped', 0.49, 0.49, { stage: 'dedupe', text: '早上习惯喝一杯乌龙茶。', date: '2026-07-04', fields: { speaker: 'owner', origin: 'said', kind: 'plan' } }),
        candidate('m-09', 'deferred', 0.5, 0.48, { stage: 'budget', text: '煤球今年做了绝育手术，恢复得很好。'.repeat(2), date: '2026-06-15' }),
        candidate('m-63', 'over_limit', 0.44, 0.44, { text: '搬家时把茶具单独打包，没有托运。', date: '2026-10-18' }),
        candidate('m-18', 'dropped', 0.34, 0.34, { stage: 'relative_score', text: '杭州的春天比较潮湿，需要常带伞。' }),
        candidate('m-22', 'dropped', 0.21, 0.21, { stage: 'min_score', text: '周末会去茶馆坐一会儿。', date: '2026-08-30' }),
        candidate('m-70', 'dropped', 0.18, 0.18, { stage: 'min_score', text: '尝试过一次花茶，不太习惯。'.repeat(40).slice(0, 300), cut: true }),
      ],
      more: 2,
      failed: 0,
      busy: 0,
      cut: false,
      limit: 5,
    },
  }
}

/** The core memory modes of the preview (address option core=): off, empty, some, leftout, own, unsupported, failed.
 * `some` and `leftout` answer rule "identity" (rows picked by the rule are shown); `empty` and `own` answer rule "none". */
export const CORE_MODES = ['off', 'empty', 'some', 'leftout', 'own', 'unsupported', 'failed']

const memory = (id, text, extra = {}) => ({ source: 'memories', id, text, ...extra })
// Three that the gateway picks by itself (the type "identity"), two that the owner added (one of them is also
// a row of the trial's `found` answer, so that the "already in core memory" tag can be seen), one taken out
// with its text, one taken out that no longer exists, and two that the owner added but that do not fit.
const PICKED = [
  memory('c-01', '名字叫小满，住在杭州。', { date: '2026-10-01' }),
  memory('c-02', '对花生过敏，吃东西要避开。', { date: '2026-09-14' }),
  memory('c-03', '平时用中文聊天，喜欢简短的回答。'),
]
const ADDED = [
  memory('m-45', '家里的黑猫叫煤球，喜欢睡在窗台上。', { date: '2026-09-12' }),
  memory('c-05', '每周六上午去游泳。', { date: '2026-10-08' }),
]
const TAKEN = [memory('c-06', '以前住在宁波，已经搬走了。', { date: '2026-05-02' }), { source: 'memories', id: 'c-07' }]
const NO_ROOM = [
  memory('c-08', '每年十月会去一次黄山，住在山脚的小旅馆里。', { date: '2026-08-20' }),
  memory('c-09', '喜欢在周末下午去茶馆坐一会儿，带上正在读的书。'),
]
// The memories of the trial's `found` answer that have a text: the owner can add them from the trial.
const FROM_TRIAL = trialFor('found').body.candidates.filter((c) => typeof c.text === 'string' && c.text !== '').map((c) => memory(c.id, c.text, c.date ? { date: c.date } : {}))
const KNOWN_MEMORIES = new Set([...PICKED, ...ADDED, ...TAKEN, ...NO_ROOM, ...FROM_TRIAL].map((entry) => entry.id))
const length = (text) => Array.from(text).length

/**
 * What the core route answers in a mode, as { status, body }. `marks` is what the owner has chosen so far
 * ({ [id]: 'add' | 'remove' | 'none' }, kept by the preview server): it moves memories between the lists the way
 * the gateway does, so that pressing a button shows its result. The memories are invented.
 */
export function coreFor(mode, marks = {}) {
  if (mode === 'off' || mode === 'unsupported' || mode === 'failed') return { status: 200, body: { ok: false, code: mode } }
  const day = '2026-11-28'
  if (mode === 'empty') return { status: 200, body: { ok: true, day, core: [], leftOut: [], removed: [], characters: 0, budget: 800, rule: 'none' } }
  // `own`: the rule is off, so nothing is picked by it and only what the owner added is there.
  const byRule = mode !== 'own'
  const picked = []
  const added = []
  const removed = []
  const leftOut = []
  const gone = (entry) => ({ source: entry.source, id: entry.id, ...(entry.text === undefined ? {} : { text: entry.text }), ...(entry.date ? { date: entry.date } : {}) })
  for (const entry of PICKED) {
    const mark = marks[entry.id]
    if (mark === 'add') added.push({ ...entry, how: 'added' })
    else if (!byRule) continue
    else if (mark === 'remove') removed.push(gone(entry))
    else picked.push({ ...entry, how: 'rule' })
  }
  for (const entry of ADDED) {
    const mark = marks[entry.id]
    if (mark === 'remove') removed.push(gone(entry))
    else if (mark !== 'none') added.push({ ...entry, how: 'added' })
  }
  for (const entry of TAKEN) {
    if (!byRule) continue
    const mark = marks[entry.id]
    if (entry.text === undefined) {
      if (mark !== 'none') removed.push(gone(entry))
    } else if (mark === 'none') picked.push({ ...entry, how: 'rule' })
    else if (mark === 'add') added.push({ ...entry, how: 'added' })
    else removed.push(gone(entry))
  }
  if (mode === 'leftout') {
    for (const entry of NO_ROOM) {
      const mark = marks[entry.id]
      if (mark === 'remove') removed.push(gone(entry))
      else if (mark !== 'none') leftOut.push(gone(entry))
    }
  }
  for (const entry of FROM_TRIAL) {
    if (PICKED.concat(ADDED, TAKEN).some((known) => known.id === entry.id)) continue
    const mark = marks[entry.id]
    if (mark === 'add') added.push({ ...entry, how: 'added' })
    else if (mark === 'remove') removed.push(gone(entry))
  }
  const core = [...added, ...picked] // the gateway gives what the owner added first, then what the rule picked
  const characters = core.reduce((sum, entry) => sum + length(entry.text), 0)
  // In the mode that shows what did not fit, the budget is just above what the first lists use.
  const baseCharacters = [...PICKED, ...ADDED].reduce((sum, entry) => sum + length(entry.text), 0)
  const budget = mode === 'leftout' ? Math.max(baseCharacters + 10, characters) : 800
  return { status: 200, body: { ok: true, day, core, leftOut, removed, characters, budget, rule: byRule ? 'identity' : 'none' } }
}

/** One mark posted to the preview's core route: remembered in `marks` when the memory is one of the made-up ones. */
export function applyCoreMark(marks, entry) {
  if (!entry || typeof entry !== 'object' || typeof entry.id !== 'string' || !['add', 'remove', 'none'].includes(entry.mark)) return { status: 400, body: { code: 'bad-mark' } }
  if (!KNOWN_MEMORIES.has(entry.id)) return { status: 200, body: { ok: false, code: 'unknown' } }
  marks[entry.id] = entry.mark
  return { status: 200, body: { ok: true, changed: 1 } }
}

/**
 * The stored memories modes of the preview (address option memories=): some (one store, a long list to page and search),
 * several (a second store that keeps no cues), few (one page), empty, unsupported, unavailable and failed (the answer of
 * every action is that code), and savefails (everything works but saving the cues and taking a mark off).
 */
export const MEMORIES_MODES = ['some', 'several', 'few', 'empty', 'unsupported', 'unavailable', 'failed', 'savefails']

// The stored memories of the preview: [text, date, fields, cues]. Invented, like all the others.
const STORED = [
  ['早上习惯喝一杯乌龙茶，不加糖。', '2026-11-01', { kind: 'preference' }, ['早饭', '茶']],
  ['下午也改喝龙井了，不再喝咖啡。', '2026-11-03', undefined, undefined],
  ['上个月搬到了杭州，住在西湖附近。', '2026-10-20', { kind: 'event', event_date: '2026-10-20' }, ['新家', '搬家']],
  ['每周六上午去游泳。', '2026-10-08', { kind: 'plan' }, undefined],
  ['对花生过敏，吃东西要避开。', '2026-09-14', { kind: 'identity' }, ['过敏', '点菜']],
  ['家里的黑猫叫煤球，喜欢睡在窗台上。', '2026-09-12', { kind: 'entity' }, ['猫', '宠物']],
  ['煤球今年做了绝育手术，恢复得很好。', '2026-06-15', undefined, undefined],
  ['杭州的春天比较潮湿，需要常带伞。', '2026-03-22', undefined, ['下雨天']],
  ['I prefer short answers in English when I ask about code.', '2026-08-02', { kind: 'preference' }, ['code review']],
  ['去年冬天在西湖边住了三个月，每天早上沿着苏堤走一圈。'.repeat(14), '2026-03-09', { kind: 'event', event_date: '2026-01-05' }, ['冬天', '苏堤']],
  ['喜欢在周末下午去茶馆坐一会儿，带上正在读的书。', null, undefined, undefined],
  // Replaced by the memory before it (m-002): the one memory of the preview that shows the tag.
  ['下午习惯喝一杯咖啡，常去楼下那家店。', '2026-10-25', { kind: 'preference', superseded_by: 'm-002' }, ['下午茶']],
]
// Thirty-five travel notes, a few of them long (cut in the list) and a few without a date.
for (let day = 1; day <= 35; day += 1) {
  const long = day % 4 === 0
  STORED.push([`旅行记录第 ${day} 天：` + '早上出发，中午在路边小店吃面，下午在湖边走了很久。'.repeat(long ? 14 : 1), day % 11 === 0 ? null : `2026-04-${String(1 + (day % 28)).padStart(2, '0')}`, undefined, day % 6 === 0 ? ['旅行'] : undefined])
}
const ARCHIVED = [
  ['以前的笔记：书架第二层放着旧杂志。', '2025-12-02'],
  ['以前的笔记：门口的鞋柜里有备用钥匙。', '2025-11-18'],
  ['以前的笔记：打印机的墨盒在抽屉里。', null],
]
const stamp = (n) => String(n).padStart(3, '0')
const MEMORIES_SOURCE = 'memories'
const MEMORIES_STORE = STORED.map(([text, date, fields, cues], at) => ({ source: MEMORIES_SOURCE, id: `m-${stamp(at + 1)}`, text, date, fields, cues }))
const ARCHIVE_STORE = ARCHIVED.map(([text, date], at) => ({ source: 'archive', id: `a-${stamp(at + 1)}`, text, date, fields: undefined, cues: undefined }))
const CUE_BREAK = new RegExp('[\\n\\r\\v\\f\\x1c-\\x1e\\x85' + String.fromCharCode(0x2028, 0x2029) + ']')
const chars = (text) => Array.from(text)

/** The cues the gateway would keep for a list, or null when it would refuse it: at most 6 strings, 1 to 60 characters, no line break; repeats dropped. */
function cleanedCues(cues) {
  if (!Array.isArray(cues) || cues.length > 6) return null
  const out = []
  for (const cue of cues) {
    const text = typeof cue === 'string' ? cue.trim() : ''
    if (!text || chars(text).length > 60 || CUE_BREAK.test(text)) return null
    if (!out.includes(text)) out.push(text)
  }
  return out
}

/**
 * What the memories route answers in a mode, as { status, body }, for one request body ({ action: 'list' | 'get' | 'cues', ... }).
 * `kept` is { cues: { [id]: [...] }, marks?: { [id]: null } }: the cues the owner has saved so far and the marks taken off, kept by the
 * preview server per mode; a save puts them there and every later answer shows them (an emptied list is kept as an empty one).
 * The memories are invented.
 */
export function memoriesFor(mode, body, kept = { cues: {} }) {
  if (!body || typeof body !== 'object' || !['list', 'get', 'cues', 'replaced'].includes(body.action)) return { status: 400, body: { code: 'bad-request' } }
  const bad = { status: 400, body: { code: 'bad-request' } }
  const text = (key, max) => typeof body[key] === 'string' && body[key] !== '' && chars(body[key]).length <= max
  if (body.action === 'list') {
    if (body.query !== undefined && (typeof body.query !== 'string' || chars(body.query).length > 200)) return bad
    if (body.offset !== undefined && !(Number.isInteger(body.offset) && body.offset >= 0 && body.offset <= 1000000)) return bad
    if (body.limit !== undefined && !(Number.isInteger(body.limit) && body.limit >= 1 && body.limit <= 50)) return bad
    if (body.source !== undefined && !text('source', 128)) return bad
  } else {
    if (!text('source', 128) || !text('id', 512)) return bad
    if (body.action === 'cues' && cleanedCues(body.cues) === null) return bad
    // The page takes a mark off and never sets one.
    if (body.action === 'replaced' && body.by !== null) return bad
  }
  if (mode === 'unsupported' || mode === 'unavailable' || mode === 'failed') return { status: 200, body: { ok: false, code: mode } }
  const stores = mode === 'empty' ? [] : mode === 'few' ? [MEMORIES_STORE.slice(0, 3)] : mode === 'several' ? [MEMORIES_STORE, ARCHIVE_STORE] : [MEMORIES_STORE]
  const names = mode === 'several' ? [MEMORIES_SOURCE, 'archive'] : [MEMORIES_SOURCE]
  const all = stores.flat()
  const marks = kept.marks || null
  const cuesOf = (entry) => (Object.prototype.hasOwnProperty.call(kept.cues, entry.id) ? kept.cues[entry.id] : entry.cues || [])
  // The memory as the gateway gives it: the text is whole here and cut by the caller; date, fields and cues only when there are some.
  const shaped = (entry) => {
    const out = { source: entry.source, id: entry.id, text: entry.text, length: chars(entry.text).length }
    if (entry.date) out.date = entry.date
    if (entry.fields) out.fields = { ...entry.fields }
    if (out.fields && out.fields.superseded_by && marks && Object.prototype.hasOwnProperty.call(marks, entry.id)) delete out.fields.superseded_by
    if (out.fields && Object.keys(out.fields).length === 0) delete out.fields
    const cues = cuesOf(entry)
    if (cues.length) out.cues = [...cues]
    return out
  }
  if (body.action === 'list') {
    const query = typeof body.query === 'string' ? body.query.trim().toLowerCase() : ''
    if (body.source !== undefined && !names.includes(body.source)) return { status: 200, body: { ok: false, code: 'failed' } }
    const matching = all
      .filter((entry) => body.source === undefined || entry.source === body.source)
      .filter((entry) => !query || entry.text.toLowerCase().includes(query) || cuesOf(entry).some((cue) => cue.toLowerCase().includes(query)))
    // Newest first, no date last; the same day in the order of the stores, then by id.
    const rank = (entry) => names.indexOf(entry.source)
    matching.sort((a, b) => (a.date ? (b.date ? (a.date < b.date ? 1 : a.date > b.date ? -1 : 0) : -1) : (b.date ? 1 : 0)) || rank(a) - rank(b) || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0))
    const offset = body.offset === undefined ? 0 : body.offset
    const limit = body.limit === undefined ? 20 : body.limit
    const memories = matching.slice(offset, offset + limit).map((entry) => {
      const whole = shaped(entry)
      const cut = whole.length > 300
      return { ...whole, text: cut ? chars(whole.text).slice(0, 300).join('') : whole.text, ...(cut ? { cut: true } : {}) }
    })
    return {
      status: 200,
      body: {
        ok: true, memories, total: matching.length, offset,
        stores: stores.length === 0 ? [{ source: MEMORIES_SOURCE, count: 0, listable: true, cues: true }] : stores.map((store, at) => ({ source: names[at], count: store.length, listable: true, cues: names[at] === MEMORIES_SOURCE })),
      },
    }
  }
  const found = all.find((entry) => entry.source === body.source && entry.id === body.id)
  if (body.action === 'get') return found ? { status: 200, body: { ok: true, memory: shaped(found) } } : { status: 200, body: { ok: false, code: 'unknown' } }
  if (!found) return { status: 200, body: { ok: false, code: 'unknown' } }
  if (found.source !== MEMORIES_SOURCE) return { status: 200, body: { ok: false, code: 'cannot' } }
  if (mode === 'savefails') return { status: 200, body: { ok: false, code: 'failed' } }
  if (body.action === 'replaced') {
    kept.marks = { ...(kept.marks || {}), [found.id]: null }
    return { status: 200, body: { ok: true, by: null } }
  }
  const cues = cleanedCues(body.cues)
  kept.cues[found.id] = cues
  return { status: 200, body: { ok: true, cues: [...cues] } }
}
