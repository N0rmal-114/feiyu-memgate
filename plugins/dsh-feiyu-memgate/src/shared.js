// Names and small pure helpers that more than one module of the plugin needs (src/plugin.js and the
// modules it wires up). Holds no state and reads no setting; a module imports from here, never from
// plugin.js. Logs name kinds of failure only: kindOf() gives an error name or code, never its message.

import { codePointLength, pyStrip } from './query.js'

export const PLUGIN_NAME = 'dsh-feiyu-memgate'

// Session format v4 wants a producer-owned source kind; the old shared {kind: 'plugin'} wrapper is
// refused (packages/session/session-format-v3-to-v4/src/message-sources.ts:9-10; the third-party
// form is plugin:<name>, session-format-v3-to-v4/README.md:120-134). 'recall' is the host's form for
// material brought in from elsewhere (packages/llm/llm/src/message.ts:54-66, :100).
export const SOURCE_KIND = 'plugin:' + PLUGIN_NAME

// The two forms of a plugin message: the memory block and the note that a lookup failed.
export const FORM_RECALL = 'recall'
export const FORM_NOTICE = 'notice'
// The second block of a turn (advanced.afterthought, advanced.conversationPool): memories this conversation
// brought to mind. A block like the first, not a notice.
export const FORM_POOL = 'pool'
// The core memory block (advanced.coreMemory): the few memories about the owner given at the start of a
// conversation. Its own form, so the recall logic never mistakes it for a block of this turn's lookup.
export const FORM_CORE = 'core'

export const MAX_REMEMBER_CHARS = 4000 // gateway limit per message
export const MAX_QUERY_CHARS = 500 // gateway limit per query

// The label sent with every recall and remember: where the request comes from and what triggered
// it. Constants only, nothing from the conversation. The built-in gateway ignores it; an operator's
// own stages and guards can read it. With advanced.toolMoods on, a search made through memgate_search may
// also carry `mood`, one of six fixed words chosen by the chat model (src/tools.js builds that context as a
// new object; these constants are never changed); no other request does, and nothing else from the
// conversation is in the label. The built-in gateway's mood stage reads that one key.
export const REQUEST_CONTEXT = Object.freeze({
  turn: Object.freeze({ channel: 'dsh', via: 'turn' }),
  search: Object.freeze({ channel: 'dsh', via: 'search' }),
  followup: Object.freeze({ channel: 'dsh', via: 'followup' }),
  tool: Object.freeze({ channel: 'dsh', via: 'tool' }),
  capture: Object.freeze({ channel: 'dsh', via: 'capture' }),
  trial: Object.freeze({ channel: 'dsh', via: 'trial' }),
  core: Object.freeze({ channel: 'dsh', via: 'core' }),
})

// The account this DSH reports to the gateway (advanced.speakerAccount): dsh:name, or the default when the
// setting does not hold one. Mirrors the shape the gateway takes for an account of the platform dsh.
export const DEFAULT_ACCOUNT = 'dsh:local'
const ACCOUNT = /^dsh:[a-z0-9][a-z0-9_.-]{0,31}$/
export const speakerAccount = (advanced) => (typeof advanced?.speakerAccount === 'string' && ACCOUNT.test(advanced.speakerAccount) ? advanced.speakerAccount : DEFAULT_ACCOUNT)

export const isObject = (v) => v !== null && typeof v === 'object' && !Array.isArray(v)

// The gateway's results[].excerpt: { start, end, of }, the span of a long memory that the text holds. The three
// numbers as a new object when the value is a plain object with three non-negative integers, else null (the
// item is then shown as a whole memory).
export function cleanExcerpt(value) {
  if (!isObject(value)) return null
  const { start, end, of } = value
  for (const n of [start, end, of]) if (!Number.isSafeInteger(n) || n < 0) return null
  return { start, end, of }
}

export const MAX_CUES = 6 // gateway limit of recall cues per memory
export const MAX_CUE_CHARS = 60 // gateway limit of one cue, after trimming
// What Python's str.splitlines() breaks a line at: a cue holding one is refused by the gateway.
const LINE_BREAK = new RegExp('[\\n\\r\\v\\f\\x1c-\\x1e\\x85' + String.fromCharCode(0x2028, 0x2029) + ']')

// The recall cues the model gave, as the list to send with a memory (message "cues"): a new list of the strings
// that are usable (trimmed, 1 to 60 characters, no line break), exact repeats dropped, at most the first six. The
// gateway refuses a whole list for one bad cue, so what cannot be used is dropped here and the memory is still
// saved; [] when nothing is left (the request then has no "cues" key). The same rules as the gateway's clean_cues.
export function cleanCues(value) {
  const out = []
  if (!Array.isArray(value)) return out
  for (const item of value) {
    if (typeof item !== 'string') continue
    const text = pyStrip(item)
    if (!text || codePointLength(text) > MAX_CUE_CHARS || LINE_BREAK.test(text) || out.includes(text)) continue
    out.push(text)
    if (out.length >= MAX_CUES) break
  }
  return out
}

export const MAX_REPLACES = 3 // gateway limit of quotes in a message's "replaces"
export const MAX_REPLACE_CHARS = 500 // gateway limit of one quote, after trimming

// The quotes of stored memories a message replaces (message "replaces"): a new list of the strings that are usable
// (trimmed, 1 to 500 characters), exact repeats dropped, at most the first three. What cannot be used is dropped
// and the memory is still saved; [] when nothing is left (the request then has no "replaces" key).
export function cleanReplaces(value) {
  const out = []
  if (!Array.isArray(value)) return out
  for (const item of value) {
    if (typeof item !== 'string') continue
    const text = pyStrip(item)
    if (!text || codePointLength(text) > MAX_REPLACE_CHARS || out.includes(text)) continue
    out.push(text)
    if (out.length >= MAX_REPLACES) break
  }
  return out
}

export const isUserOrigin =(m) => isObject(m) && m.role === 'user' && m.source?.kind === 'user'
export const isSubagent = (header) => header?.origin === 'subagent' || (Number.isInteger(header?.delegationDepth) && header.delegationDepth > 0)

export function textOf(message) {
  const content = message?.content
  if (typeof content === 'string') return content
  if (!Array.isArray(content)) return ''
  return content.filter((b) => isObject(b) && b.type === 'text' && typeof b.text === 'string').map((b) => b.text).join('\n')
}

// A kind of failure fit for a log line: an error name or code, never its message.
export function kindOf(error) {
  const code = error?.code
  if (typeof code === 'string' && /^[A-Z0-9_]{1,40}$/.test(code)) return code
  const name = error?.name
  return typeof name === 'string' && /^[A-Za-z]{1,40}$/.test(name) ? name : 'error'
}

// Resolves to the value, or to null when the time runs out or the signal aborts first.
export function within(promise, timeoutMs, signal) {
  return new Promise((resolve) => {
    if (signal?.aborted) return resolve(null)
    let timer = null
    const done = (value) => {
      if (timer) clearTimeout(timer)
      signal?.removeEventListener?.('abort', onAbort)
      resolve(value)
    }
    const onAbort = () => done(null)
    timer = setTimeout(() => done(null), timeoutMs)
    signal?.addEventListener?.('abort', onAbort, { once: true })
    Promise.resolve(promise).then(done, () => done(null))
  })
}

export const sessionIdOf = (session) => session?.id ?? session?.header?.id
