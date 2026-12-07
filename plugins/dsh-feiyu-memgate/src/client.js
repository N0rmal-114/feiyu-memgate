// Client for the feiyu-memgate gateway, over fetch. Every method resolves, none rejects.
//
// A port of the gateway's Python client (client/http.py). Out of scope in this version:
// tenants (tenant_id, the tenant token, tenant-bound clients) and from_env. A plugin talks to
// one gateway with one token. recall and remember take an optional "context" (a small flat
// object of labels) and send it as the request's "context" when it passes the gateway's own
// check; one that does not is dropped with a warning, and the request goes out without it.
//
// Logs go through logger.warn and name only the kind of failure ("http 500 busy", "timeout"):
// never the query, a memory text, an item id or the token. The error code of an answer is
// logged only when it is a short plain identifier, so a server cannot smuggle text into the log.
//
// Nothing is ever cut to fit: a query or a message over the gateway's limits is not sent at
// all (recallDetail gives null, remember gives 'failed'). Error answers are told apart by their
// stable "code", never by their text.
//
// Known, deliberate differences from the Python client:
//   - fetch does not expose "connected, not yet sent", so a deadline that fires before any answer
//     is 'unsure' for a write (Python says 'failed' if it fires while still connecting); a refused
//     connection or a failed name lookup is still 'failed'.
//   - JSON.parse reads 3.0 as the integer 3 and rejects NaN/Infinity, which Python accepts or
//     treats as a float; the gateway sends neither.
import { codePointLength, pyStrip } from './query.js'
import { MAX_CUES, cleanCues, cleanExcerpt, cleanReplaces } from './shared.js'

const MAX_QUERY_CHARS = 500 // gateway limit for /v1/recall
const MAX_REMEMBER_CHARS = 4000 // gateway limit per message for /v1/remember
const MAX_TOTAL_CHARS = 16000 // gateway limit for all messages of one /v1/remember
const MAX_MESSAGES = 20 // gateway limit of messages per /v1/remember
const MAX_TIME_CHARS = 40 // gateway limit of a message's optional "time"
const MAX_SPEAKER_CHARS = 64 // gateway limit of a message's optional "speaker" and "about"
const MAX_USED = 20 // gateway limit of items per /v1/used
const MAX_CONTEXT_KEYS = 16 // gateway limit of keys in a request's optional "context"
const MAX_CONTEXT_KEY_CHARS = 64 // gateway limit of a context key's length
const MAX_CONTEXT_VALUE_CHARS = 200 // gateway limit of a context string value's length
// The optional message keys that become record fields of the memory (the gateway's REQUEST_FIELDS).
const CHANNEL = /^[a-z0-9][a-z0-9_.:-]{0,63}$/
const ORIGINS = ['said', 'tool', 'curated', 'derived']
export const KINDS = ['identity', 'preference', 'event', 'plan', 'entity']
export const MOODS = ['sad', 'angry', 'anxious', 'tired', 'lonely', 'happy'] // the six moods of the gateway (model.py MOODS), in its order
const FIELD_KEYS = ['speaker', 'about', 'channel', 'audience', 'origin', 'event_date', 'kind', 'mood', 'superseded_by'] // the keys of a row's "fields"
const MAX_RESPONSE_BYTES = 256 * 1024
const MAX_ERROR_BYTES = 4096

// Outcomes of one POST. NOT_SENT and REJECTED are definite failures; UNSURE means the request
// may have reached the gateway and done its work. LIMITED: the day's write cap is used up.
const OK = 'ok'
const NOT_SENT = 'not_sent'
const REJECTED = 'rejected'
const UNSURE = 'unsure'
const LIMITED = 'limited'

// Error codes that say for sure nothing was stored (besides every bad_* code).
const DEFINITE_CODES = new Set([
  'guard_error', 'forbidden', 'unknown_tenant', 'tenant_mismatch', 'too_large', 'unauthorized',
  'rate_limited', 'busy', 'length_required', 'not_found', 'method_not_allowed',
])

// Errors that happen before a request leaves this machine.
const PRE_SEND_CODES = new Set([
  'ECONNREFUSED', 'ENOTFOUND', 'EAI_AGAIN', 'EHOSTUNREACH', 'ENETUNREACH', 'EADDRNOTAVAIL',
  'UND_ERR_CONNECT_TIMEOUT', 'ERR_INVALID_URL',
])

const isObject = (v) => v !== null && typeof v === 'object' && !Array.isArray(v)

function failure(status, code) {
  if (code === 'daily_limit') return LIMITED
  if (code !== null && (DEFINITE_CODES.has(code) || code.startsWith('bad_'))) return REJECTED
  return status >= 400 && status < 500 ? REJECTED : UNSURE
}

// Mirrors the gateway's _valid_context: a plain object of at most MAX_CONTEXT_KEYS keys, each key
// a non-empty string of at most MAX_CONTEXT_KEY_CHARS characters, each value a boolean, a finite
// number or a string of at most MAX_CONTEXT_VALUE_CHARS characters.
export function validContext(value) {
  if (!isObject(value)) return false
  const proto = Object.getPrototypeOf(value)
  if (proto !== Object.prototype && proto !== null) return false
  const keys = Object.keys(value)
  if (keys.length > MAX_CONTEXT_KEYS) return false
  for (const key of keys) {
    if (!key || codePointLength(key) > MAX_CONTEXT_KEY_CHARS) return false
    const item = value[key]
    if (typeof item === 'boolean') continue
    if (typeof item === 'number') {
      if (!Number.isFinite(item)) return false
      continue
    }
    if (typeof item !== 'string' || codePointLength(item) > MAX_CONTEXT_VALUE_CHARS) return false
  }
  return true
}

// A real calendar date written YYYY-MM-DD and nothing else (the gateway's _valid_event_date).
export function validEventDate(value) {
  if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false
  const [year, month, day] = value.split('-').map(Number)
  if (year < 1 || month < 1 || month > 12 || day < 1) return false
  return day <= new Date(Date.UTC(2000 + (year % 400), month, 0)).getUTCDate()
}

// Whether `value` is acceptable as the optional message key `key` (the gateway's _valid_field).
function validField(key, value) {
  if (typeof value !== 'string') return false
  if (key === 'channel') return CHANNEL.test(value)
  if (key === 'event_date') return validEventDate(value)
  return (key === 'origin' ? ORIGINS : key === 'mood' ? MOODS : KINDS).includes(value)
}

const count = (value) => (Number.isInteger(value) && value > 0 ? value : 0)

// The messages as the gateway takes them, or null when one breaks a gateway limit.
function cleanMessages(messages) {
  if (!Array.isArray(messages) || messages.length === 0 || messages.length > MAX_MESSAGES) return null
  const clean = []
  let total = 0
  for (const m of messages) {
    if (!isObject(m) || (m.role !== 'user' && m.role !== 'assistant')) return null
    const content = m.content
    if (typeof content !== 'string' || !pyStrip(content)) return null
    const length = codePointLength(content)
    if (length > MAX_REMEMBER_CHARS) return null
    total += length
    if (total > MAX_TOTAL_CHARS) return null
    const item = { role: m.role, content }
    for (const [key, cap] of [['time', MAX_TIME_CHARS], ['speaker', MAX_SPEAKER_CHARS]]) {
      const value = m[key]
      if (value === null || value === undefined) continue
      if (typeof value !== 'string' || codePointLength(value) > cap) return null
      item[key] = value
    }
    for (const key of ['channel', 'origin', 'event_date', 'kind', 'mood']) {
      const value = m[key]
      if (value === null || value === undefined) continue
      if (!validField(key, value)) return null
      item[key] = value
    }
    const about = m.about
    if (about !== null && about !== undefined) {
      if (typeof about !== 'string' || codePointLength(about) > MAX_SPEAKER_CHARS) return null
      item.about = about
    }
    // Recall cues: unusable ones are dropped here (the gateway would refuse the whole list); none left, no key.
    const cues = cleanCues(m.cues)
    if (cues.length > 0) item.cues = cues
    // Replaced memories: the same, unusable quotes are dropped. Only advanced.toolReplaces ever puts this key in a message.
    const replaces = cleanReplaces(m.replaces)
    if (replaces.length > 0) item.replaces = replaces
    clean.push(item)
  }
  return clean
}

const MAX_CORE_ITEMS = 100 // the most items of one list of a core memory answer the plugin keeps
export const MAX_SOURCE_CHARS = 128 // gateway limit of a source name in /v1/used and /v1/standing/core
export const MAX_ID_CHARS = 512 // gateway limit of a memory id there
export const CORE_MARKS = Object.freeze(['add', 'remove', 'none'])
const HOW = /^[a-z_]{1,24}$/ // how an item came into the core ('added', 'rule'): a short plain word or nothing

const OUTCOMES = new Set(['delivered', 'dropped', 'deferred', 'over_limit', 'not_reached'])

// One item of a core memory list as the plugin may rely on it, or null: only the listed keys, strings only,
// id and source not empty. A text is required unless `textOptional` (a removed memory that is gone has none).
function cleanCoreItem(c, { textOptional = false, how = false } = {}) {
  if (!isObject(c) || typeof c.id !== 'string' || !c.id || typeof c.source !== 'string' || !c.source) return null
  if (typeof c.text !== 'string' && !textOptional) return null
  const out = { id: c.id, source: c.source }
  if (typeof c.text === 'string') out.text = c.text
  if (typeof c.date === 'string') out.date = c.date
  if (how && typeof c.how === 'string' && HOW.test(c.how)) out.how = c.how
  return out
}

function cleanCoreList(list, options) {
  const out = []
  for (const item of list) {
    const clean = cleanCoreItem(item, options)
    if (clean) out.push(clean)
    if (out.length >= MAX_CORE_ITEMS) break
  }
  return out
}

const MAX_LIST_QUERY_CHARS = 200 // gateway limit of the search text of /v1/memories/list, after trimming
const MAX_LIST_OFFSET = 1000000 // gateway limit of its offset
const MAX_LIST_LIMIT = 50 // gateway limit of its page size

// One memory of the owner's view as the page may rely on it, or null: source, id and text are strings (source and id not
// empty); only the documented keys pass. `length` is the gateway's count of the whole text (the text's own length when
// the gateway gave none); the cues pass cleanCues; fields only holds the known keys, as strings.
function cleanMemory(m) {
  if (!isObject(m) || typeof m.source !== 'string' || !m.source || typeof m.id !== 'string' || !m.id || typeof m.text !== 'string') return null
  const out = { source: m.source, id: m.id, text: m.text, length: Number.isInteger(m.length) && m.length >= 0 ? m.length : codePointLength(m.text) }
  if (typeof m.date === 'string') out.date = m.date
  if (isObject(m.fields)) {
    const fields = {}
    for (const key of FIELD_KEYS) if (typeof m.fields[key] === 'string') fields[key] = m.fields[key]
    if (Object.keys(fields).length) out.fields = fields
  }
  const cues = cleanCues(m.cues)
  if (cues.length > 0) out.cues = cues
  return out
}

// One store of the owner's list: the count (null when the store could not be read), whether it lists records, whether it keeps cues.
function cleanStore(s) {
  if (!isObject(s) || typeof s.source !== 'string' || !s.source) return null
  return { source: s.source, count: Number.isInteger(s.count) && s.count >= 0 ? s.count : null, listable: s.listable === true, cues: s.cues === true }
}

// One entry of an explained recall as the page may rely on it, or null when it is not well formed.
function cleanCandidate(c) {
  if (!isObject(c) || typeof c.source !== 'string' || typeof c.id !== 'string') return null
  if (!Number.isFinite(c.found) || !Number.isFinite(c.score) || !OUTCOMES.has(c.outcome)) return null
  const out = {
    source: c.source,
    id: c.id,
    found: c.found,
    score: c.score,
    outcome: c.outcome,
    stage: typeof c.stage === 'string' ? c.stage : null,
    addedBy: typeof c.added_by === 'string' ? c.added_by : null,
  }
  if (typeof c.text === 'string') out.text = c.text
  if (typeof c.date === 'string') out.date = c.date
  if (c.cut === true) out.cut = true
  const excerpt = cleanExcerpt(c.excerpt)
  if (excerpt) out.excerpt = excerpt
  if (c.via === 'cue') out.via = 'cue' // found through a recall cue of the memory (only this value is kept)
  if (isObject(c.fields)) {
    const fields = {}
    for (const key of FIELD_KEYS) if (typeof c.fields[key] === 'string') fields[key] = c.fields[key]
    if (Object.keys(fields).length) out.fields = fields
  }
  return out
}

// A result with its excerpt checked: a well formed one is kept (as the three numbers), a malformed one is dropped.
function withExcerpt(r) {
  if (!('excerpt' in r)) return r
  const { excerpt, ...rest } = r
  const clean = cleanExcerpt(excerpt)
  return clean ? { ...rest, excerpt: clean } : rest
}

function normaliseBase(url) {
  if (typeof url !== 'string') return null
  const trimmed = pyStrip(url).replace(/\/+$/, '')
  if (!trimmed) return null
  try {
    const parsed = new URL(trimmed)
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return null
    // Like the Python client: scheme, host, port and path; no credentials, query or fragment.
    return parsed.origin + parsed.pathname.replace(/\/+$/, '')
  } catch {
    return null
  }
}

function failureKind(error) {
  const code = error?.cause?.code ?? error?.code
  if (typeof code === 'string' && /^[A-Z0-9_]{1,40}$/.test(code)) return code
  const name = error?.name
  return typeof name === 'string' && /^[A-Za-z]{1,40}$/.test(name) ? name : 'error'
}

// The body of a reply, at most `cap` bytes. Throws on overflow, on a broken stream and (through
// the abort signal) when the deadline passes.
async function readBody(response, cap) {
  const length = Number(response.headers.get('content-length'))
  if (Number.isFinite(length) && length > cap) {
    await response.body?.cancel().catch(() => {})
    throw new RangeError('response too large')
  }
  if (!response.body) return Buffer.alloc(0)
  const reader = response.body.getReader()
  const chunks = []
  let size = 0
  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    size += value.byteLength
    if (size > cap) {
      await reader.cancel().catch(() => {})
      throw new RangeError('response too large')
    }
    chunks.push(value)
  }
  return Buffer.concat(chunks)
}

async function errorCode(response) {
  try {
    const data = JSON.parse(new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(await readBody(response, MAX_ERROR_BYTES)))
    return isObject(data) && typeof data.code === 'string' ? data.code : null
  } catch {
    return null
  }
}

export function createClient({ url, token, fetch: fetchImpl = globalThis.fetch, logger, recallLimit = 8 } = {}) {
  const base = normaliseBase(url)
  const secret = typeof token === 'string' ? pyStrip(token) : ''
  const configured = Boolean(base && secret)

  function warn(message) {
    try {
      logger?.warn?.(message)
    } catch {
      // a broken logger must not break a call
    }
  }

  // The optional "speaker" of a recall: a string of at most MAX_SPEAKER_CHARS characters goes into the body,
  // anything else is left out (a label never makes a call fail, as with the context).
  const validSpeaker = (speaker) => typeof speaker === 'string' && speaker !== '' && codePointLength(speaker) <= MAX_SPEAKER_CHARS
  const validAddress = (source, id) => typeof source === 'string' && source !== '' && codePointLength(source) <= MAX_SOURCE_CHARS
    && typeof id === 'string' && id !== '' && codePointLength(id) <= MAX_ID_CHARS

  // A request that is not sent: one plain warning naming the call and the kind of problem, never a value.
  function notSent(what, why) {
    warn(`memory ${what} not sent: ${why}`)
    return { ok: false, code: 'failed' }
  }

  function withSpeaker(body, speaker) {
    return typeof speaker === 'string' && speaker && codePointLength(speaker) <= MAX_SPEAKER_CHARS ? { ...body, speaker } : body
  }

  // { context } to add to a body: nothing when absent, nothing (and one warning that does not show
  // it) when invalid. A label never makes a call fail.
  function withContext(body, context, what) {
    if (context === undefined || context === null) return body
    if (!validContext(context)) {
      warn(`memory ${what}: context dropped, it breaks the gateway's limits`)
      return body
    }
    return { ...body, context: { ...context } }
  }

  // One request until an absolute deadline (timeoutMs from now). Returns [object|null, outcome, status, code]; status and
  // code are the HTTP status and the error code of an error answer (null when it had none), else absent.
  async function request(method, path, payload, timeoutMs, what, signal, withToken) {
    if (!base || (withToken && !secret)) return [null, NOT_SENT]
    if (!(Number.isFinite(timeoutMs) && timeoutMs > 0)) {
      warn(`memory ${what} not sent: deadline passed`)
      return [null, NOT_SENT]
    }
    if (signal?.aborted) {
      warn(`memory ${what} not sent: cancelled`)
      return [null, NOT_SENT]
    }
    const controller = new AbortController()
    let timedOut = false
    const timer = setTimeout(() => {
      timedOut = true
      controller.abort()
    }, timeoutMs)
    const onAbort = () => controller.abort()
    signal?.addEventListener('abort', onAbort, { once: true })
    let sent = false
    try {
      let init
      try {
        // Header values and the body are checked before anything leaves: a token with characters
        // HTTP cannot carry fails here, as 'not sent'.
        const headers = new Headers()
        if (withToken) headers.set('authorization', 'Bearer ' + secret)
        let body
        if (payload !== null) {
          headers.set('content-type', 'application/json')
          // UTF-8 as it is: \uXXXX escapes would triple the size of Chinese text and could push a
          // message that is within the limits over the gateway's 64 KiB body cap.
          body = new TextEncoder().encode(JSON.stringify(payload))
        }
        // redirect: 'error': a redirect would carry the token to another host.
        init = { method, headers, body, redirect: 'error', signal: controller.signal }
      } catch {
        warn(`memory ${what} not sent: bad request`)
        return [null, NOT_SENT]
      }
      sent = true
      const response = await fetchImpl(base + path, init)
      if (response.status !== 200) {
        const code = await errorCode(response)
        const shown = code !== null && /^[a-z0-9_]{1,40}$/.test(code) ? code : '-'
        warn(`memory ${what} failed: http ${response.status} ${shown}`)
        await response.body?.cancel().catch(() => {})
        return [null, failure(response.status, code), response.status, code]
      }
      // One deadline for the whole call: the abort signal also ends a body that drips in slowly.
      const data = JSON.parse(new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(await readBody(response, MAX_RESPONSE_BYTES)))
      if (!isObject(data)) throw new TypeError('not an object')
      return [data, OK]
    } catch (error) {
      const kind = timedOut ? 'timeout' : signal?.aborted ? 'cancelled' : failureKind(error)
      warn(`memory ${what} failed: ${kind}`)
      const code = error?.cause?.code ?? error?.code
      const beforeSend = !timedOut && !signal?.aborted && typeof code === 'string' && PRE_SEND_CODES.has(code)
      return [null, sent && !beforeSend ? UNSURE : NOT_SENT]
    } finally {
      clearTimeout(timer)
      signal?.removeEventListener('abort', onAbort)
    }
  }

  async function recallDetail(query, { timeoutMs = 8500, signal, context, speaker } = {}) {
    try {
      if (typeof query !== 'string' || !pyStrip(query)) return null
      if (codePointLength(query) > MAX_QUERY_CHARS) {
        warn(`memory recall not sent: query over ${MAX_QUERY_CHARS} characters`)
        return null
      }
      const [data] = await request('POST', '/v1/recall', withContext(withSpeaker({ query, limit: recallLimit }, speaker), context, 'recall'), timeoutMs, 'recall', signal, true)
      const results = data?.results
      if (!Array.isArray(results)) return null
      return {
        results: results.filter((r) => isObject(r) && typeof r.text === 'string').map(withExcerpt),
        more: count(data.more),
        failed: count(data.failed),
        busy: count(data.busy),
      }
    } catch {
      return null
    }
  }

  // POST /v1/explain: a recall with the reasons. { ok: true, stages, candidates, more, failed, busy,
  // cut } or { ok: false, code }: 'unsupported' when the gateway answers 403, 404 or 405 (an older
  // gateway, or explain is off for this client), 'failed' for anything else.
  async function explainRecall(query, { timeoutMs = 8500, signal, context, limit = recallLimit, speaker } = {}) {
    try {
      if (typeof query !== 'string' || !pyStrip(query)) return { ok: false, code: 'failed' }
      if (codePointLength(query) > MAX_QUERY_CHARS) {
        warn(`memory explain not sent: query over ${MAX_QUERY_CHARS} characters`)
        return { ok: false, code: 'failed' }
      }
      const [data, , status] = await request('POST', '/v1/explain', withContext(withSpeaker({ query, limit }, speaker), context, 'explain'), timeoutMs, 'explain', signal, true)
      if (status === 403 || status === 404 || status === 405) return { ok: false, code: 'unsupported' }
      if (!data || !Array.isArray(data.candidates)) return { ok: false, code: 'failed' }
      return {
        ok: true,
        stages: Array.isArray(data.stages) ? data.stages.filter((s) => typeof s === 'string') : [],
        candidates: data.candidates.map(cleanCandidate).filter((c) => c !== null),
        more: count(data.more),
        failed: count(data.failed),
        busy: count(data.busy),
        cut: data.candidates_cut === true,
      }
    } catch {
      return { ok: false, code: 'failed' }
    }
  }

  // opts.onReplaced(n): called with the answer's "replaced" (how many stored memories were marked as replaced, 0 or more)
  // when the write was taken and the answer has the count; never otherwise.
  async function rememberMessages(messages, { timeoutMs = 12000, signal, context, onReplaced } = {}) {
    try {
      const clean = cleanMessages(messages)
      if (clean === null) {
        warn("memory remember not sent: messages break the gateway's limits")
        return 'failed'
      }
      const [data, outcome] = await request('POST', '/v1/remember', withContext({ messages: clean }, context, 'remember'), timeoutMs, 'remember', signal, true)
      if (outcome === OK) {
        if (data.status === 'ok' && typeof onReplaced === 'function' && Number.isInteger(data.replaced) && data.replaced >= 0) onReplaced(data.replaced)
        return data.status === 'ok' ? 'saved' : data.status === 'skipped' ? 'skipped' : 'unsure'
      }
      return outcome === UNSURE ? 'unsure' : outcome === LIMITED ? 'limited' : 'failed'
    } catch {
      return 'failed'
    }
  }

  // opts.time: the message's own time ("2026-11-17T20:15:03+09:00", at most 40 characters), which the
  // gateway uses to date the memory. Not a Python option: the Python client's remember() takes no time.
  // opts.speaker, opts.origin, opts.kind, opts.mood, opts.eventDate: the message's own "speaker", "origin", "kind", "mood" and
  // "event_date" when given; the gateway checks them as cleanMessages does. opts.cues: a list of recall cues
  // (shared.js cleanCues), sent as the message's "cues" when any is usable. opts.replaces: quotes of stored memories this
  // one makes untrue (shared.js cleanReplaces), sent as "replaces"; opts.onReplaced is told the count the gateway answers.
  async function rememberStatus(text, opts) {
    if (typeof text !== 'string' || !pyStrip(text)) return 'failed'
    const message = { role: 'user', content: text }
    if (typeof opts?.time === 'string') message.time = opts.time
    if (typeof opts?.speaker === 'string') message.speaker = opts.speaker
    if (typeof opts?.origin === 'string') message.origin = opts.origin
    if (typeof opts?.kind === 'string') message.kind = opts.kind
    if (typeof opts?.mood === 'string') message.mood = opts.mood
    if (typeof opts?.eventDate === 'string') message.event_date = opts.eventDate
    // Recall cues: cleaned here (unusable ones dropped, the first six kept); none left, no key.
    const cues = cleanCues(opts?.cues)
    if (cues.length > 0) message.cues = cues
    const replaces = cleanReplaces(opts?.replaces)
    if (replaces.length > 0) message.replaces = replaces
    return rememberMessages([message], opts)
  }

  async function reportUsed(items, { timeoutMs = 5000, signal } = {}) {
    try {
      if (!Array.isArray(items) || items.length === 0 || items.length > MAX_USED) {
        warn(`memory used-report not sent: need 1 to ${MAX_USED} items`)
        return false
      }
      const clean = []
      for (const item of items) {
        const source = isObject(item) ? item.source : null
        const id = isObject(item) ? item.id : null
        if (typeof source !== 'string' || !source || typeof id !== 'string' || !id) {
          warn('memory used-report not sent: an item has no source or id')
          return false
        }
        clean.push({ source, id })
      }
      const [data, outcome] = await request('POST', '/v1/used', { used: clean }, timeoutMs, 'used', signal, true)
      return outcome === OK && data.status === 'ok'
    } catch {
      return false
    }
  }

  // POST /v1/standing: the owner's core memory. { ok: true, day, core: [{ id, source, text, date?, how? }], stale?,
  // leftOut?, removed?, characters?, budget? } or { ok: false, code }: 'unsupported' when the gateway answers 403, 404
  // or 405 (a gateway without core memory, or one that does not let this client or this speaker have it), 'failed'
  // for anything else, a speaker the gateway would refuse included (nothing is sent then). The detail keys come only
  // with `detail: true` (the management view: it needs the gateway's standing_edit) and only when the answer has them.
  async function standing({ timeoutMs = 7000, signal, context, speaker, detail = false } = {}) {
    try {
      if (typeof speaker !== 'string' || !speaker || codePointLength(speaker) > MAX_SPEAKER_CHARS) {
        warn('memory standing not sent: bad speaker')
        return { ok: false, code: 'failed' }
      }
      const body = withContext({ speaker }, context, 'standing')
      const [data, , status] = await request('POST', '/v1/standing', detail === true ? { ...body, detail: true } : body, timeoutMs, 'standing', signal, true)
      if (status === 403 || status === 404 || status === 405) return { ok: false, code: 'unsupported' }
      if (!data || typeof data.day !== 'string' || !Array.isArray(data.core)) return { ok: false, code: 'failed' }
      const out = { ok: true, day: data.day, core: cleanCoreList(data.core, { how: true }) }
      if (data.stale === true) out.stale = true
      if (detail === true) {
        if (Array.isArray(data.left_out)) out.leftOut = cleanCoreList(data.left_out)
        if (Array.isArray(data.removed)) out.removed = cleanCoreList(data.removed, { textOptional: true })
        if (Number.isInteger(data.characters) && data.characters >= 0) out.characters = data.characters
        if (Number.isInteger(data.budget) && data.budget >= 0) out.budget = data.budget
        if (data.rule === 'none' || data.rule === 'identity') out.rule = data.rule
      }
      return out
    } catch {
      return { ok: false, code: 'failed' }
    }
  }

  // POST /v1/standing/core: the owner adds, removes or restores core memories by hand. entries: 1 to 20 of
  // { source, id, mark: 'add' | 'remove' | 'none' }; other keys are not sent. { ok: true, changed } (how many marks
  // changed) or { ok: false, code }: 'unsupported' (403, 404 or 405 of the route), 'unknown' (the gateway's 404
  // unknown_memory: a memory that is not there; nothing was changed), 'failed'. A list the gateway would refuse
  // is not sent.
  async function markCore(entries, { timeoutMs = 7000, signal, speaker } = {}) {
    try {
      if (typeof speaker !== 'string' || !speaker || codePointLength(speaker) > MAX_SPEAKER_CHARS) {
        warn('memory core-mark not sent: bad speaker')
        return { ok: false, code: 'failed' }
      }
      if (!Array.isArray(entries) || entries.length === 0 || entries.length > MAX_USED) {
        warn(`memory core-mark not sent: need 1 to ${MAX_USED} entries`)
        return { ok: false, code: 'failed' }
      }
      const set = []
      for (const entry of entries) {
        const source = isObject(entry) ? entry.source : null
        const id = isObject(entry) ? entry.id : null
        const mark = isObject(entry) ? entry.mark : null
        if (typeof source !== 'string' || !source || codePointLength(source) > MAX_SOURCE_CHARS
          || typeof id !== 'string' || !id || codePointLength(id) > MAX_ID_CHARS || !CORE_MARKS.includes(mark)) {
          warn('memory core-mark not sent: an entry has no source, id or valid mark')
          return { ok: false, code: 'failed' }
        }
        set.push({ source, id, mark })
      }
      const [data, , status, code] = await request('POST', '/v1/standing/core', { speaker, set }, timeoutMs, 'core-mark', signal, true)
      if (status === 404 && code === 'unknown_memory') return { ok: false, code: 'unknown' }
      if (status === 403 || status === 404 || status === 405) return { ok: false, code: 'unsupported' }
      if (!data || data.status !== 'ok' || !Number.isInteger(data.changed) || data.changed < 0) return { ok: false, code: 'failed' }
      return { ok: true, changed: data.changed }
    } catch {
      return { ok: false, code: 'failed' }
    }
  }

  // POST /v1/memories/list: the owner pages through, or searches, the stored memories (the client needs the gateway's
  // `manage`). { ok: true, memories: [{ source, id, text, length, cut, date?, fields?, cues? }], total, offset,
  // stores: [{ source, count, listable, cues }] } or { ok: false, code }: 'unsupported' when the gateway answers 403, 404
  // or 405 (an older gateway, no `manage`, or a speaker that is not the owner), 'failed' for anything else, a request the
  // gateway would refuse included (nothing is sent then). Only the keys that were given go out: `query` is trimmed and an
  // empty one is no key at all.
  async function listMemories({ speaker, source, query, offset, limit, timeoutMs = 7000, signal } = {}) {
    try {
      if (!validSpeaker(speaker)) return notSent('list', 'bad speaker')
      const body = { speaker }
      if (source !== undefined && source !== null) {
        if (typeof source !== 'string' || !source || codePointLength(source) > MAX_SOURCE_CHARS) return notSent('list', 'bad source')
        body.source = source
      }
      if (query !== undefined && query !== null) {
        if (typeof query !== 'string') return notSent('list', 'bad query')
        const text = pyStrip(query)
        if (codePointLength(text) > MAX_LIST_QUERY_CHARS) return notSent('list', 'bad query')
        if (text) body.query = text
      }
      if (offset !== undefined && offset !== null) {
        if (!Number.isInteger(offset) || offset < 0 || offset > MAX_LIST_OFFSET) return notSent('list', 'bad offset')
        body.offset = offset
      }
      if (limit !== undefined && limit !== null) {
        if (!Number.isInteger(limit) || limit < 1 || limit > MAX_LIST_LIMIT) return notSent('list', 'bad limit')
        body.limit = limit
      }
      const [data, , status] = await request('POST', '/v1/memories/list', body, timeoutMs, 'list', signal, true)
      if (status === 403 || status === 404 || status === 405) return { ok: false, code: 'unsupported' }
      if (!data || !Array.isArray(data.memories) || !Array.isArray(data.stores)) return { ok: false, code: 'failed' }
      if (!Number.isInteger(data.total) || data.total < 0 || !Number.isInteger(data.offset) || data.offset < 0) return { ok: false, code: 'failed' }
      const memories = []
      for (const item of data.memories) {
        const clean = cleanMemory(item)
        if (clean) memories.push({ ...clean, cut: isObject(item) && item.cut === true })
      }
      return { ok: true, memories, total: data.total, offset: data.offset, stores: data.stores.map(cleanStore).filter((s) => s !== null) }
    } catch {
      return { ok: false, code: 'failed' }
    }
  }

  // POST /v1/memories/get: one memory whole. { ok: true, memory: { source, id, text, length, date?, fields?, cues? } } or
  // { ok: false, code }: 'unknown' (the gateway's 404 unknown_memory: not there, or not visible), 'unsupported' (403, 404
  // or 405 of the route), 'failed'. A source or id the gateway would refuse is not sent.
  async function getMemory({ speaker, source, id, timeoutMs = 7000, signal } = {}) {
    try {
      if (!validSpeaker(speaker)) return notSent('get', 'bad speaker')
      if (!validAddress(source, id)) return notSent('get', 'bad source or id')
      const [data, , status, code] = await request('POST', '/v1/memories/get', { speaker, source, id }, timeoutMs, 'get', signal, true)
      if (status === 404 && code === 'unknown_memory') return { ok: false, code: 'unknown' }
      if (status === 403 || status === 404 || status === 405) return { ok: false, code: 'unsupported' }
      const memory = data ? cleanMemory(data.memory) : null
      return memory ? { ok: true, memory } : { ok: false, code: 'failed' }
    } catch {
      return { ok: false, code: 'failed' }
    }
  }

  // POST /v1/memories/cues: replaces the recall cues of one memory; an empty list removes them. { ok: true, cues } (what is
  // stored now) or { ok: false, code }: 'unknown' (404 unknown_memory), 'cannot' (the gateway's 409 unsupported: a store
  // that cannot keep cues), 'unsupported' (403, 404 or 405 of the route), 'failed'. A list the gateway would refuse is not
  // sent, and neither is one with a cue that cleanCues would drop: leaving it out quietly could erase cues the caller meant
  // to keep (a list of unusable cues must never turn into the empty list).
  async function setCues({ speaker, source, id, cues, timeoutMs = 12000, signal } = {}) {
    try {
      if (!validSpeaker(speaker)) return notSent('cues', 'bad speaker')
      if (!validAddress(source, id)) return notSent('cues', 'bad source or id')
      if (!Array.isArray(cues) || cues.length > MAX_CUES || cues.some((cue) => cleanCues([cue]).length !== 1)) return notSent('cues', 'bad cues')
      const [data, , status, code] = await request('POST', '/v1/memories/cues', { speaker, source, id, cues: cleanCues(cues) }, timeoutMs, 'cues', signal, true)
      if (status === 404 && code === 'unknown_memory') return { ok: false, code: 'unknown' }
      if (status === 409 && code === 'unsupported') return { ok: false, code: 'cannot' }
      if (status === 403 || status === 404 || status === 405) return { ok: false, code: 'unsupported' }
      if (!data || data.status !== 'ok' || !Array.isArray(data.cues)) return { ok: false, code: 'failed' }
      return { ok: true, cues: cleanCues(data.cues) }
    } catch {
      return { ok: false, code: 'failed' }
    }
  }

  // POST /v1/memories/replaced: marks one memory as replaced by another of the same store (`by`: its address), or takes the
  // mark off (`by: null`). { ok: true, by } (the mark now stored: an address or null) or { ok: false, code }: 'unknown' (404
  // unknown_memory), 'cannot' (the gateway's 409 unsupported: a store that keeps no fields), 'unsupported' (403, 404 or 405
  // of the route), 'failed'. A request the gateway would refuse is not sent. The Memories tab only ever takes a mark off.
  async function setReplaced({ speaker, source, id, by, timeoutMs = 12000, signal } = {}) {
    try {
      if (!validSpeaker(speaker)) return notSent('replaced', 'bad speaker')
      if (!validAddress(source, id)) return notSent('replaced', 'bad source or id')
      if (by !== null && (typeof by !== 'string' || !by || codePointLength(by) > MAX_ID_CHARS || by === id)) return notSent('replaced', 'bad by')
      const [data, , status, code] = await request('POST', '/v1/memories/replaced', { speaker, source, id, by }, timeoutMs, 'replaced', signal, true)
      if (status === 404 && code === 'unknown_memory') return { ok: false, code: 'unknown' }
      if (status === 409 && code === 'unsupported') return { ok: false, code: 'cannot' }
      if (status === 403 || status === 404 || status === 405) return { ok: false, code: 'unsupported' }
      if (!data || data.status !== 'ok' || !(data.superseded_by === null || typeof data.superseded_by === 'string')) return { ok: false, code: 'failed' }
      return { ok: true, by: data.superseded_by }
    } catch {
      return { ok: false, code: 'failed' }
    }
  }

  // GET /healthz needs no token and none is sent. null when the gateway does not answer 200.
  async function health({ deep = false, timeoutMs = 2000, signal } = {}) {
    try {
      const [data] = await request('GET', deep ? '/healthz?deep=1' : '/healthz', null, timeoutMs, 'health', signal, false)
      return data
    } catch {
      return null
    }
  }

  return { configured, recallDetail, explainRecall, rememberStatus, rememberMessages, reportUsed, standing, markCore, listMemories, getMemory, setCues, setReplaced, health }
}
