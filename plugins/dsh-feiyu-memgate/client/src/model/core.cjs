'use strict'
// Core memory (Retrieval tab): the answer of the host half's core route turned into what the panel shows.
// Pure. The answer is { ok: true, day, core, leftOut, removed, characters, budget, rule } (src/routes.js; `rule`
// is 'identity' when the gateway also picks by type, else 'none'): `core`
// holds { source, id, text, date?, how } with how 'added' (the owner added it) or 'rule' (picked by the
// type "identity"), `leftOut` the memories the owner added that did not fit the budget, `removed` the ones the
// owner took out (the text is missing when the memory no longer exists). A button sends a mark for one row:
// 'none' clears the owner's choice, 'remove' takes out one a rule picked, 'add' puts one in.

// The text for each reason the panel has nothing to list; anything else reads as a failure.
const ERRORS = {
  off: 'core.off',
  unavailable: 'core.unavailable',
  unsupported: 'core.unsupported',
  failed: 'core.failed',
}

// The tag that says how a core memory got there.
const HOW = {
  added: 'core.how.added',
  rule: 'core.how.rule',
}

/** The key of the message for the code of a failed read. */
function errorKey(code) {
  return Object.prototype.hasOwnProperty.call(ERRORS, code) ? ERRORS[code] : ERRORS.failed
}

/** The key of the line under a row whose change did not go through. */
function rowErrorKey(code) {
  return code === 'unknown' ? 'core.rowUnknown' : 'core.rowFailed'
}

/** What names one memory in the page's state: the busy flags and the lines under rows are kept by it. */
function keyOf(source, id) {
  return String(source) + '\n' + String(id)
}

const isRow = (value) => value !== null && typeof value === 'object' && typeof value.source === 'string' && typeof value.id === 'string'

/** One list of the answer as the panel draws it; `mark` is what the button of each row sends. */
function listOf(value, mark, { howOf = false } = {}) {
  if (!Array.isArray(value)) return []
  return value.filter(isRow).map((entry) => {
    const how = howOf && Object.prototype.hasOwnProperty.call(HOW, entry.how) ? entry.how : null
    return {
      key: keyOf(entry.source, entry.id),
      source: entry.source,
      id: entry.id,
      text: typeof entry.text === 'string' ? entry.text : null,
      date: typeof entry.date === 'string' ? entry.date : null,
      how,
      mark: typeof mark === 'function' ? mark(how) : mark,
    }
  })
}

/**
 * The three lists of an answer. Taking out a memory the owner added clears that choice ('none'); taking out one a
 * rule picked is a choice of its own ('remove'); putting one back clears the choice ('none').
 */
function rows(answer) {
  const a = answer && typeof answer === 'object' ? answer : {}
  return {
    core: listOf(a.core, (how) => (how === 'added' ? 'none' : 'remove'), { howOf: true }),
    leftOut: listOf(a.leftOut, 'none'),
    removed: listOf(a.removed, 'none'),
  }
}

/** How many memories are in the core and how much of the budget they use. */
function summary(answer) {
  const a = answer && typeof answer === 'object' ? answer : {}
  const whole = (n) => (Number.isInteger(n) && n >= 0 ? n : 0)
  return { count: listOf(a.core, 'none').length, characters: whole(a.characters), budget: whole(a.budget) }
}

/** Nothing in the core, nothing that did not fit and nothing taken out. */
function isEmpty(answer) {
  const list = rows(answer)
  return list.core.length === 0 && list.leftOut.length === 0 && list.removed.length === 0
}

/** Whether a memory is in the core or among the ones the owner added that did not fit. */
function holds(answer, source, id) {
  const list = rows(answer)
  return [...list.core, ...list.leftOut].some((row) => row.source === source && row.id === id)
}

/** Whether a row of the recall trial can be added to the core: it needs a text, an id and a source. */
function canAdd(row) {
  return Boolean(row) && typeof row.text === 'string' && row.text !== '' && typeof row.id === 'string' && row.id !== '' && typeof row.source === 'string' && row.source !== ''
}

/** The key of the text of an empty panel: the longer one only when the gateway picks by type (`rule` is "identity"). */
function emptyKey(answer) {
  return answer && typeof answer === 'object' && answer.rule === 'identity' ? 'core.emptyIdentity' : 'core.empty'
}

/** The key of the tag text of a core row, or null for a row that carries no known way in. */
function howKey(how) {
  return Object.prototype.hasOwnProperty.call(HOW, how) ? HOW[how] : null
}

module.exports = { errorKey, rowErrorKey, keyOf, rows, summary, isEmpty, holds, canAdd, howKey, emptyKey }
