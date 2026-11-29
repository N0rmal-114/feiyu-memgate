// What a conversation was given, and what a second lookup found for the next turn (prototype).
//
// Pure rules over plain objects: no host API, no clock, no I/O. src/plugin.js wires them to the host.
// The state lives in memory only, per session id, and is never written or logged.
//
// Per session:
//   turn     the number of user turns a lookup was planned for
//   open     a lookup was planned for the turn that is running (cleared when it ends)
//   pending  { forTurn, memories }: what a finished second lookup found, meant for turn `forTurn`
//   items    memory text -> { text, date, source, strength, turn }: what this conversation was given
//   excerpts "source+id" -> the spans { start, end } of a long memory already given as excerpts (see repeatsExcerpt)
import { meaningful } from './query.js'
import { cleanExcerpt } from './shared.js'

export const DECAY = 0.8 // multiplied into every strength at the start of a turn
export const FORGET_BELOW = 0.2 // an item weaker than this is dropped
export const PICK_FROM = 0.3 // an item at least this strong may be brought back (given once: about five turns)
export const MAX_ITEMS = 24 // per session; beyond it the weakest go
export const MAX_SESSIONS = 64 // the least recently used session goes first
export const MENTION_MIN = 3 // characters a message and a memory must share to count as a mention
export const MAX_EXCERPT_MEMORIES = 200 // long memories whose given spans one session remembers; beyond it the oldest go

// ASCII words too common to show that a message is about a memory.
const STOP_WORDS = new Set([
  'the', 'and', 'for', 'are', 'was', 'were', 'but', 'not', 'you', 'your', 'his', 'her', 'its', 'our', 'their',
  'with', 'that', 'this', 'these', 'those', 'have', 'has', 'had', 'from', 'they', 'them', 'what', 'when', 'who',
  'will', 'would', 'can', 'could', 'about', 'into', 'than', 'then', 'there', 'here', 'also', 'just', 'all', 'any',
  'user', 'users',
])

const WORD_RE = /[A-Za-z0-9]+/g
const NOT_ASCII_RE = /[^\u0000-\u007f]+/g

// The runs of meaningful characters of a text: whatever lies between two characters that `meaningful` drops
// (a space, punctuation, an emoji) ends a run, so two words never join into one.
function runsOf(text) {
  if (typeof text !== 'string') return []
  const runs = []
  let run = ''
  for (const ch of text) {
    if (meaningful(ch)) {
      run += ch
    } else if (run) {
      runs.push(run)
      run = ''
    }
  }
  if (run) runs.push(run)
  return runs
}

function wordsOf(runs) {
  const words = new Set()
  for (const run of runs) {
    for (const word of run.match(WORD_RE) ?? []) {
      const lower = word.toLowerCase()
      if (lower.length >= MENTION_MIN && !STOP_WORDS.has(lower)) words.add(lower)
    }
  }
  return words
}

function windowsOf(runs) {
  const windows = new Set()
  for (const run of runs) {
    for (const part of run.match(NOT_ASCII_RE) ?? []) {
      const points = Array.from(part)
      for (let i = 0; i + MENTION_MIN <= points.length; i++) windows.add(points.slice(i, i + MENTION_MIN).join(''))
    }
  }
  return windows
}

/**
 * Whether a user message mentions a memory: they share a run of at least MENTION_MIN meaningful
 * characters. Text without spaces (Chinese, Japanese) is compared by any shared run of that length; for
 * words written in ASCII letters and digits the shared run must be a whole word, because three letters
 * inside different words say nothing, and the commonest English words do not count.
 */
export function mentions(message, memoryText) {
  const a = runsOf(message)
  const b = runsOf(memoryText)
  if (!a.length || !b.length) return false
  const words = wordsOf(b)
  if (words.size) for (const word of wordsOf(a)) if (words.has(word)) return true
  const windows = windowsOf(b)
  if (windows.size) for (const window of windowsOf(a)) if (windows.has(window)) return true
  return false
}

const isObject = (v) => v !== null && typeof v === 'object' && !Array.isArray(v)

/**
 * The part of a result the pool keeps: its text, date and source label, its id and its excerpt (when it is a
 * piece of a longer memory: three non-negative integers, else it is left out); null for an unusable one.
 */
export function memoryOf(result) {
  if (!isObject(result) || typeof result.text !== 'string' || !result.text) return null
  const memory = { text: result.text }
  if (typeof result.date === 'string') memory.date = result.date
  if (typeof result.source === 'string') memory.source = result.source
  if (typeof result.id === 'string' && result.id) memory.id = result.id
  const excerpt = cleanExcerpt(result.excerpt)
  if (excerpt) memory.excerpt = excerpt
  return memory
}

function freshState() {
  return { turn: 0, open: false, pending: null, items: new Map(), excerpts: new Map() }
}

/**
 * The state of every conversation: a map capped at MAX_SESSIONS, least recently used out first.
 * touch() creates a session and counts as a use; peek() reads without either.
 */
export function createPool() {
  const sessions = new Map()
  return {
    touch(id) {
      let state = sessions.get(id)
      if (state) {
        sessions.delete(id)
      } else {
        state = freshState()
        while (sessions.size >= MAX_SESSIONS) sessions.delete(sessions.keys().next().value)
      }
      sessions.set(id, state)
      return state
    },
    peek: (id) => sessions.get(id),
    drop: (id) => sessions.delete(id),
    clear: () => sessions.clear(),
    clearPending() {
      for (const state of sessions.values()) state.pending = null
    },
    get size() {
      return sessions.size
    },
    ids: () => [...sessions.keys()],
  }
}

/**
 * A new user turn begins: count it, and with `decay` weaken every item and drop the ones below
 * FORGET_BELOW. Then every item the message mentions gains 1.
 */
export function advance(state, { decay = false, message = null } = {}) {
  state.turn += 1
  if (!decay) return
  for (const [key, item] of state.items) {
    item.strength *= DECAY
    if (item.strength < FORGET_BELOW) state.items.delete(key)
  }
  if (typeof message === 'string' && message) {
    for (const item of state.items.values()) if (mentions(message, item.text)) item.strength += 1
  }
}

/** The assistant's reply used what a memory says: every item the reply mentions gains 1 (the rule of `advance`). */
export function reinforce(state, reply) {
  if (typeof reply !== 'string' || !reply) return
  for (const item of state.items.values()) if (mentions(reply, item.text)) item.strength += 1
}

/** Memories were given this turn: a new one enters at strength 1, a known one gains 1; both take the turn number. */
export function enter(state, memories, turn = state.turn) {
  for (const raw of Array.isArray(memories) ? memories : []) {
    const memory = memoryOf(raw)
    if (!memory) continue
    const known = state.items.get(memory.text)
    if (known) {
      known.strength += 1
      known.turn = turn
      if (memory.date !== undefined) known.date = memory.date
      if (memory.source !== undefined) known.source = memory.source
      if (memory.id !== undefined) known.id = memory.id
      if (memory.excerpt !== undefined) known.excerpt = memory.excerpt
    } else {
      state.items.set(memory.text, { ...memory, strength: 1, turn })
    }
  }
  evict(state)
}

// Over MAX_ITEMS the weakest go; of equal strength the one given longest ago, then the one entered first.
function evict(state) {
  if (state.items.size <= MAX_ITEMS) return
  const order = [...state.items.values()].map((item, index) => ({ item, index }))
  order.sort((x, y) => x.item.strength - y.item.strength || x.item.turn - y.item.turn || x.index - y.index)
  for (const { item } of order.slice(0, state.items.size - MAX_ITEMS)) state.items.delete(item.text)
}

/**
 * The items to bring back: at least PICK_FROM strong, not `skip`ped (a predicate over the text), strongest
 * first, then most recently given, then in the order they entered; at most `limit`.
 */
export function pick(state, { limit, skip = () => false } = {}) {
  const order = [...state.items.values()].map((item, index) => ({ item, index }))
    .filter(({ item }) => item.strength >= PICK_FROM && !skip(item.text))
  order.sort((x, y) => y.item.strength - x.item.strength || y.item.turn - x.item.turn || x.index - y.index)
  return order.slice(0, Math.max(0, limit)).map(({ item }) => withPiece({ text: item.text, date: item.date, source: item.source }, item))
}

// What marks a memory as a piece of a longer one, copied from `from` onto `to` when it has them.
function withPiece(to, from) {
  if (from.id !== undefined) to.id = from.id
  if (from.excerpt !== undefined) to.excerpt = from.excerpt
  return to
}

/**
 * Keep what a second lookup found for turn `forTurn`. It is for that turn only: once the turn has begun
 * (state.turn reached it) the answer is late and dropped. Returns whether it was kept.
 */
export function offer(state, memories, forTurn) {
  if (!Number.isInteger(forTurn) || state.turn >= forTurn) return false
  const kept = (Array.isArray(memories) ? memories : []).map(memoryOf).filter(Boolean)
  if (!kept.length) return false
  state.pending = { forTurn, memories: kept }
  return true
}

/** Take what is pending (and clear it): the memories when they are meant for the current turn, else none. */
export function takePending(state) {
  const pending = state.pending
  state.pending = null
  return pending && pending.forTurn === state.turn ? pending.memories : []
}

// ---------------------------------------------------------------- long memories given as excerpts
// A memory longer than the whole budget of a recall comes as one piece of at most 600 characters. The text rule
// of skipRepeats does not catch the next recall's piece of the same memory when it is another piece, and a
// different piece is new information. So the spans given are remembered per memory, in memory, for the
// conversation only (the state goes with the conversation and is never written).

const spanKey = (memory) => (typeof memory?.source === 'string' && memory.source && typeof memory?.id === 'string' && memory.id ? `${memory.source}\n${memory.id}` : null)

/** How many characters of [start, end) lie inside the (sorted, disjoint) spans. */
function covered(spans, start, end) {
  let n = 0
  for (const span of spans) n += Math.max(0, Math.min(end, span.end) - Math.max(start, span.start))
  return n
}

/**
 * Whether `memory` is an excerpt of a memory (source and id) of which this conversation was already given
 * spans that hold at least half of the excerpt's characters. False for a whole memory, a memory without a
 * source and an id, and a malformed excerpt.
 */
export function repeatsExcerpt(state, memory) {
  const key = spanKey(memory)
  const excerpt = cleanExcerpt(memory?.excerpt)
  if (key === null || !excerpt || excerpt.end <= excerpt.start) return false
  const spans = state.excerpts.get(key)
  if (!spans) return false
  return covered(spans, excerpt.start, excerpt.end) * 2 >= excerpt.end - excerpt.start
}

/** `memory` was given as an excerpt: remember its span (merged with the ones next to it). Nothing for what repeatsExcerpt never answers true for. */
export function noteExcerpt(state, memory) {
  const key = spanKey(memory)
  const excerpt = cleanExcerpt(memory?.excerpt)
  if (key === null || !excerpt || excerpt.end <= excerpt.start) return
  const merged = []
  let { start, end } = excerpt
  for (const span of state.excerpts.get(key) ?? []) {
    if (span.end < start || span.start > end) merged.push(span)
    else {
      start = Math.min(start, span.start)
      end = Math.max(end, span.end)
    }
  }
  merged.push({ start, end })
  merged.sort((a, b) => a.start - b.start)
  state.excerpts.delete(key) // the newest memory last: the oldest go first
  state.excerpts.set(key, merged)
  while (state.excerpts.size > MAX_EXCERPT_MEMORIES) state.excerpts.delete(state.excerpts.keys().next().value)
}

// ---------------------------------------------------------------- the recent pool (advanced.recentPool)
// What a conversation was still using is saved when a turn ends, and the first turn of the next
// conversation may carry a few of those memories. The rules here are pure: the plugin reads and writes the
// file (src/recent.js) and supplies the time.

export const RECENT_VERSION = 1
export const RECENT_FROM = 0.5 // an item at least this strong is saved and may be carried
export const RECENT_MAX_ITEMS = 12 // items in the file
export const FUTURE_SLACK_MS = 24 * 60 * 60 * 1000 // a file dated later than this ahead of now is not trusted
const DAY_MS = 24 * 60 * 60 * 1000
const MAX_FIELD = 4000 // longest text, date or source of a saved item (the gateway's limit per memory)
const MAX_SESSION_ID = 200

// Strongest first, then most recently given, then in the order they entered.
function strongest(state) {
  return [...state.items.values()].map((item, index) => ({ item, index }))
    .filter(({ item }) => item.strength >= RECENT_FROM)
    .sort((x, y) => y.item.strength - x.item.strength || y.item.turn - x.item.turn || x.index - y.index)
    .map(({ item }) => item)
}

/**
 * What to save from a session's state: { version, saved, session, items } with the items of strength
 * RECENT_FROM or more, strongest first, at most RECENT_MAX_ITEMS, each with nothing but text, date, source and
 * strength. `now` is a time in milliseconds; null when there is no usable time or session id.
 */
export function snapshot(state, { session, now }) {
  if (typeof session !== 'string' || !session || session.length > MAX_SESSION_ID || !Number.isFinite(now)) return null
  const items = strongest(state).slice(0, RECENT_MAX_ITEMS).map((item) => {
    const out = { text: item.text }
    if (typeof item.date === 'string') out.date = item.date
    if (typeof item.source === 'string') out.source = item.source
    if (item.excerpt !== undefined) out.excerpt = item.excerpt
    out.strength = item.strength
    return out
  })
  return { version: RECENT_VERSION, saved: new Date(now).toISOString(), session, items }
}

/**
 * Whether to write `fresh` over what the file holds (`existing`, a validated object or null). A snapshot with
 * items is always written. One without items only replaces a file of the same session: a conversation that
 * used nothing must not erase the one before it. Returns the object to write, or null for no write.
 */
export function planSave(fresh, existing) {
  if (!fresh) return null
  if (fresh.items.length) return fresh
  return existing && existing.session === fresh.session ? fresh : null
}

/**
 * A loaded value checked and cleaned, or null when it is not a saved recent pool: wrong version, no usable
 * session id or time, no items array. Items that do not have a text and a strength are left out.
 */
export function parseSaved(value) {
  if (!isObject(value) || value.version !== RECENT_VERSION) return null
  const { session, saved, items } = value
  if (typeof session !== 'string' || !session || session.length > MAX_SESSION_ID) return null
  if (typeof saved !== 'string' || !Number.isFinite(Date.parse(saved))) return null
  if (!Array.isArray(items)) return null
  const clean = []
  for (const raw of items) {
    if (!isObject(raw) || typeof raw.text !== 'string' || !raw.text || raw.text.length > MAX_FIELD) continue
    if (typeof raw.strength !== 'number' || !Number.isFinite(raw.strength)) continue
    const item = { text: raw.text, strength: raw.strength }
    if (typeof raw.date === 'string' && raw.date.length <= MAX_FIELD) item.date = raw.date
    if (typeof raw.source === 'string' && raw.source.length <= MAX_FIELD) item.source = raw.source
    const excerpt = cleanExcerpt(raw.excerpt)
    if (excerpt) item.excerpt = excerpt
    clean.push(item)
  }
  return { version: RECENT_VERSION, saved, session, items: clean }
}

/**
 * The memories a new conversation `session` carries from what was saved (`parseSaved` output), given the time
 * `now` (ms), the days it is kept and the most to carry. Nothing from the same conversation, from a file older
 * than `days` days or dated more than a day ahead of now. Items of strength RECENT_FROM or more, strongest
 * first (the order of the file for equal strength), at most `size`, as { text, date, source }.
 */
export function carry(saved, { session, now, days, size }) {
  if (!saved || saved.session === session || !Number.isFinite(now)) return []
  const at = Date.parse(saved.saved)
  if (!Number.isFinite(at) || now - at > days * DAY_MS || at - now > FUTURE_SLACK_MS) return []
  return saved.items.map((item, index) => ({ item, index }))
    .filter(({ item }) => item.strength >= RECENT_FROM)
    .sort((x, y) => y.item.strength - x.item.strength || x.index - y.index)
    .slice(0, Math.max(0, size))
    .map(({ item }) => withPiece({ text: item.text, date: item.date, source: item.source }, { excerpt: item.excerpt }))
}
