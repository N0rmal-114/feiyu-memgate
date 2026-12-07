'use strict'
// The Memories tab: the answers of the host half's memories route turned into what the tab shows, and the rules of
// the cue editor. Pure. A list answer is { ok: true, memories, total, offset, stores } (src/routes.js): a memory is
// { source, id, text, length, cut, date?, fields?, cues? } (the text is the first 300 characters; `cut` says there is
// more) and a store { source, count, listable, cues }. Reading one memory gives the whole text. A cue is a short
// phrase that names a moment when the memory should come to mind; the limits are the gateway's (constants.cjs).

const { MAX_CUES, MAX_CUE_CHARS, MEMORIES_PAGE, MEMORIES_QUERY_MAX_CHARS } = require('../constants.cjs')
const { keyOf } = require('./core.cjs')

// The types of a memory the page has a word for (the keys are 'trial.kind.' plus the value, shared with the recall trial).
const KINDS = ['identity', 'preference', 'event', 'plan', 'entity']
// The moods of a memory the page has a word for (the keys are 'trial.mood.' plus the value).
const MOODS = ['sad', 'angry', 'anxious', 'tired', 'lonely', 'happy']

// What the gateway refuses in a cue: a line break of any kind (the same set as Python's str.splitlines()).
const LINE_BREAK = new RegExp('[\\n\\r\\v\\f\\x1c-\\x1e\\x85' + String.fromCharCode(0x2028, 0x2029) + ']')

const count = (text) => Array.from(text).length
const isRow = (value) => value !== null && typeof value === 'object' && typeof value.source === 'string' && value.source !== '' && typeof value.id === 'string' && value.id !== '' && typeof value.text === 'string'
const strings = (value) => (Array.isArray(value) ? value.filter((item) => typeof item === 'string' && item !== '') : [])
const whole = (n) => (Number.isInteger(n) && n >= 0 ? n : 0)

/** The key of the message for a code of a failed read of the list; anything that is not known reads as a failure. */
function errorKey(code) {
  return code === 'unavailable' ? 'memories.unavailable' : code === 'unsupported' ? 'memories.unsupported' : 'memories.failed'
}

/** The key of the line under the cue editor when a save did not go through. */
function cueErrorKey(code) {
  return code === 'unknown' ? 'memories.cues.unknown' : code === 'cannot' ? 'memories.cues.cannot' : 'memories.cues.failed'
}

/** The key of the line under the control that takes a mark off when it did not go through. */
function replacedErrorKey(code) {
  return code === 'unknown' ? 'memories.replaced.unknown' : code === 'cannot' ? 'memories.replaced.cannot' : 'memories.replaced.failed'
}

/** Whether a memory's fields say that a newer memory replaces it (the gateway's `superseded_by`, the address of that memory). */
function isReplaced(fields) {
  return fields !== null && typeof fields === 'object' && typeof fields.superseded_by === 'string' && fields.superseded_by !== ''
}

/** The key of the line under an open memory whose whole text could not be read. */
function detailErrorKey(code) {
  return code === 'unknown' ? 'memories.detailUnknown' : 'memories.detailFailed'
}

/** The key of the tag that says how many cues a memory has (it is only drawn when there are some). */
function cueCountKey(n) {
  return n === 1 ? 'memories.cueCountOne' : 'memories.cueCount'
}

/** The key of the text of a list with nothing in it: a search that matched nothing, or a store with no memory. */
function emptyKey(searching) {
  return searching ? 'memories.noMatch' : 'memories.empty'
}

/** The type, the mood and the event date of a memory, as { key, values } of the page's texts; a value the page has no word for is left out. */
function factsOf(fields) {
  if (fields === null || typeof fields !== 'object') return []
  const facts = []
  if (KINDS.includes(fields.kind)) facts.push({ key: 'trial.kind.' + fields.kind, values: {} })
  if (MOODS.includes(fields.mood)) facts.push({ key: 'trial.mood.' + fields.mood, values: {} })
  if (typeof fields.event_date === 'string' && fields.event_date !== '') facts.push({ key: 'trial.field.eventDate', values: { date: fields.event_date } })
  return facts
}

/** The memories of a list answer as the list draws them; `key` is what names one in the page's state (the same as core memory's). */
function rows(answer) {
  const list = answer && Array.isArray(answer.memories) ? answer.memories : []
  return list.filter(isRow).map((m) => {
    const cues = strings(m.cues)
    const fields = {}
    if (m.fields !== null && typeof m.fields === 'object') {
      if (typeof m.fields.kind === 'string') fields.kind = m.fields.kind
      if (typeof m.fields.mood === 'string') fields.mood = m.fields.mood
      if (typeof m.fields.event_date === 'string') fields.event_date = m.fields.event_date
      if (isReplaced(m.fields)) fields.superseded_by = m.fields.superseded_by
    }
    return {
      key: keyOf(m.source, m.id),
      source: m.source,
      id: m.id,
      text: m.text,
      length: Number.isInteger(m.length) && m.length >= 0 ? m.length : count(m.text),
      cut: m.cut === true,
      date: typeof m.date === 'string' ? m.date : null,
      cues,
      cueCount: cues.length,
      fields,
    }
  })
}

/** The stores of a list answer: { source, count (null when it could not be read), listable, cues }. */
function stores(answer) {
  const list = answer && Array.isArray(answer.stores) ? answer.stores : []
  return list.filter((s) => s !== null && typeof s === 'object' && typeof s.source === 'string' && s.source !== '').map((s) => ({
    source: s.source,
    count: Number.isInteger(s.count) && s.count >= 0 ? s.count : null,
    listable: s.listable === true,
    cues: s.cues === true,
  }))
}

/** Whether there is more than one store, which is when the list names a memory's store and offers the choice of one. */
function multiStore(answer) {
  return stores(answer).length > 1
}

/** What a store is called in the choice: its name and, when it is known, how many memories it holds. */
function storeLabel(store) {
  return store.count === null || store.count === undefined ? store.source : store.source + ' · ' + store.count
}

/** Whether a store keeps cues (the editor is there only then); a store the list did not name is taken to keep none. */
function keepsCues(answer, source) {
  return stores(answer).some((s) => s.source === source && s.cues)
}

/** The line above the list: how many memories there are, or how many a search found. */
function summaryOf(answer, searching) {
  const total = whole(answer && answer.total)
  const key = searching ? (total === 1 ? 'memories.foundOne' : 'memories.found') : (total === 1 ? 'memories.totalOne' : 'memories.total')
  return { key, values: { count: total } }
}

/** The numbers of "a to b of N" and the offsets of the two buttons; both buttons are off at the ends and while loading. */
function paging(answer, loading) {
  const offset = whole(answer && answer.offset)
  const total = whole(answer && answer.total)
  const shown = rows(answer).length
  return {
    from: shown > 0 ? offset + 1 : 0,
    to: offset + shown,
    total,
    canPrev: !loading && offset > 0,
    canNext: !loading && offset + MEMORIES_PAGE < total,
    prev: Math.max(0, offset - MEMORIES_PAGE),
    next: offset + MEMORIES_PAGE,
  }
}

/** The search text as it is sent: trimmed; null when it is only white space or longer than the gateway takes. */
function searchText(text) {
  if (typeof text !== 'string') return null
  const trimmed = text.trim()
  return trimmed !== '' && count(trimmed) <= MEMORIES_QUERY_MAX_CHARS ? trimmed : null
}

/** Whether a text can be searched for. */
function canSearch(text) {
  return searchText(text) !== null
}

/** The body of a call for one page: only the keys that are set, and a page is twenty memories. */
function listBody(view) {
  const v = view && typeof view === 'object' ? view : {}
  const body = {}
  const query = searchText(v.query)
  if (query !== null) body.query = query
  if (typeof v.source === 'string' && v.source !== '') body.source = v.source
  body.offset = whole(v.offset)
  body.limit = MEMORIES_PAGE
  return body
}

/**
 * What an open memory shows: the whole text once it is read (`memory`, the answer of the get call), else the cut text
 * of its row; its date, its type and event date, and the cues that are stored. The stored memory is the truth, so
 * the cues are the ones it came back with, not the row's.
 */
function detail(row, memory) {
  const got = memory !== null && memory !== undefined && typeof memory === 'object' && typeof memory.text === 'string'
  if (!got) return { text: row.text, whole: false, cut: row.cut, date: row.date, facts: factsOf(row.fields), cues: row.cues.slice(), replaced: isReplaced(row.fields) }
  return {
    text: memory.text,
    whole: true,
    cut: false,
    date: typeof memory.date === 'string' ? memory.date : row.date,
    facts: factsOf(memory.fields !== undefined ? memory.fields : row.fields),
    cues: strings(memory.cues),
    replaced: isReplaced(memory.fields),
  }
}

/** The cues a read memory (the answer of the get call) came back with: its strings, or none. */
function storedCues(memory) {
  return memory !== null && typeof memory === 'object' ? strings(memory.cues) : []
}

/** The answer with the cues of one row replaced (no cues is no key); the same answer when that row is not there. */
function withCues(answer, key, cues) {
  if (!answer || !Array.isArray(answer.memories)) return answer
  const at = answer.memories.findIndex((m) => isRow(m) && keyOf(m.source, m.id) === key)
  if (at < 0) return answer
  const next = Object.assign({}, answer.memories[at])
  if (cues.length > 0) next.cues = cues.slice()
  else delete next.cues
  const memories = answer.memories.slice()
  memories[at] = next
  return Object.assign({}, answer, { memories })
}

/** The fields without the mark; a memory that is left with none has no `fields` at all (the gateway leaves empty ones out). */
function withoutMarkFields(fields) {
  const next = Object.assign({}, fields)
  delete next.superseded_by
  return Object.keys(next).length > 0 ? next : null
}

/** A read memory (the answer of the get call) without its mark; the same value when it is not an object. */
function withoutMark(memory) {
  if (memory === null || typeof memory !== 'object') return memory
  const next = Object.assign({}, memory)
  const fields = withoutMarkFields(memory.fields)
  if (fields !== null) next.fields = fields
  else delete next.fields
  return next
}

/** The answer with the mark taken off one row; the same answer when that row is not there. */
function withoutReplaced(answer, key) {
  if (!answer || !Array.isArray(answer.memories)) return answer
  const at = answer.memories.findIndex((m) => isRow(m) && keyOf(m.source, m.id) === key)
  if (at < 0) return answer
  const memories = answer.memories.slice()
  memories[at] = withoutMark(answer.memories[at])
  return Object.assign({}, answer, { memories })
}

/** A cue as it would be kept: trimmed; null when it is empty, too long or holds a line break. */
function cueText(input) {
  if (typeof input !== 'string') return null
  const text = input.trim()
  return text !== '' && count(text) <= MAX_CUE_CHARS && !LINE_BREAK.test(text) ? text : null
}

/** Whether the cues are already the most a memory can have. */
function isFull(cues) {
  return cues.length >= MAX_CUES
}

/** Whether what was typed can be added to the cues: a usable cue, and room for one more. */
function canAddCue(cues, input) {
  return cueText(input) !== null && !isFull(cues)
}

/**
 * What adding the typed cue does: { cues, input, added }. A cue that is already there is not added twice and the
 * box is cleared; one the gateway would refuse, or one that finds the list full, changes nothing and the text stays.
 */
function addCue(cues, input) {
  const text = cueText(input)
  if (text === null) return { cues, input, added: false }
  if (cues.includes(text)) return { cues, input: '', added: false }
  if (isFull(cues)) return { cues, input, added: false }
  return { cues: cues.concat([text]), input: '', added: true }
}

/** The cues without the one at a position; the same cues when there is none there. */
function removeCue(cues, index) {
  if (!Number.isInteger(index) || index < 0 || index >= cues.length) return cues
  return cues.filter((cue, at) => at !== index)
}

/** Whether two lists of cues are the same, in the same order. */
function sameCues(a, b) {
  return a.length === b.length && a.every((cue, at) => cue === b[at])
}

/** Whether Save does something: the list differs from what is stored (an empty list is a change when cues are stored). */
function canSave(stored, draft) {
  return !sameCues(stored, draft)
}

module.exports = {
  PAGE: MEMORIES_PAGE, MAX_CUES, keyOf, errorKey, cueErrorKey, replacedErrorKey, isReplaced, withoutMark, withoutReplaced, detailErrorKey, cueCountKey, emptyKey, rows, stores, multiStore, storeLabel, keepsCues,
  summaryOf, paging, searchText, canSearch, listBody, detail, storedCues, withCues, cueText, isFull, canAddCue, addCue, removeCue, sameCues, canSave,
}
