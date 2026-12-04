'use strict'

// The React hooks that talk to the host half: useStatus (polled), useChangelog (read once) and
// useModels (polled, plus the clicks of the model list); useCopy, which talks to the clipboard;
// useSend, which posts a feedback report to the project's receiver; useTrial, which asks for one
// recall to be explained; useCore, which keeps the core memory and the owner's marks; and useMemories, which keeps the
// memory list, the open memory and the cue edits of the Memories tab.
// They own the timers and the "still mounted" flag; they know nothing about how the data is drawn.

const { useEffect, useRef, useState } = require('./react.cjs')
const { STATUS_POLL_MS, MODELS_POLL_MS, MODELS_BUSY_POLL_MS, SAVED_NOTE_MS } = require('./constants.cjs')
const { copyText } = require('./clipboard.cjs')
const { fetchStatus, fetchChangelog, fetchModels, postModels, fetchCore, postCore, fetchMemories, fetchMemory, postCues, postReplaced, sendFeedback } = require('./net.cjs')
const { addCue, canSave, isReplaced, keepsCues, listBody, removeCue, searchText, storedCues, withCues, withoutMark, withoutReplaced } = require('./model/memories.cjs')

/** The changelog, read once when the page mounts: { loading, data }; data stays null when the read failed. */
function useChangelog(fetchImpl) {
  const [state, setState] = useState({ loading: true, data: null })
  useEffect(() => {
    let alive = true
    fetchChangelog(fetchImpl).then(
      (data) => { if (alive) setState({ loading: false, data }) },
      () => { if (alive) setState({ loading: false, data: null }) },
    )
    return () => { alive = false }
  }, [])
  return state
}

/**
 * The status, read on mount and every STATUS_POLL_MS: { loading, data, error, refresh, refreshSoon }.
 * A failed read keeps the last data and only sets `error` (a code such as 'HTTP 403', or 'network').
 */
function useStatus(fetchImpl) {
  const [state, setState] = useState({ loading: true, data: null, error: null })
  const alive = useRef(true)
  const load = useRef(null)
  load.current = () => fetchStatus(fetchImpl).then(
    (data) => { if (alive.current) setState({ loading: false, data, error: null }) },
    (error) => { if (alive.current) setState((previous) => ({ loading: false, data: previous.data, error: (error && error.code) || 'network' })) },
  )
  useEffect(() => {
    alive.current = true
    load.current()
    const timer = setInterval(() => load.current(), STATUS_POLL_MS)
    return () => {
      alive.current = false
      clearInterval(timer)
    }
  }, [])
  return Object.assign({}, state, {
    refresh: () => load.current(),
    // The gateway restarts after most changes: read again once it has had a moment.
    refreshSoon: () => setTimeout(() => { if (alive.current) load.current() }, 1500),
  })
}

/**
 * The local model list and its clicks: { view, error, pending, refusal, reload, send }.
 *   view     what GET feiyu-memgate/models last answered (src/setup.js view()), or null
 *   error    the code of the last failed read or click, or null; a failure keeps the last view
 *   pending  a click is on its way
 *   refusal  the problem the host half gave for the last click it refused, or null
 *   send     post one click ({ action, id?, ... }); the answer carries the new view
 * The list is read more often while a download or an installation runs. `onDone` is called once when
 * a setup reaches its end, because the retrieval tier follows a model that became active.
 */
function useModels(fetchImpl, onDone) {
  const [state, setState] = useState({ view: null, error: null })
  const [pending, setPending] = useState(false)
  const [refusal, setRefusal] = useState(null)
  const alive = useRef(true)
  const load = useRef(null)
  const lastPhase = useRef(null)
  load.current = () => fetchModels(fetchImpl).then(
    (view) => { if (alive.current) setState({ view, error: null }) },
    (error) => { if (alive.current) setState((previous) => ({ view: previous.view, error: (error && error.code) || 'network' })) },
  )
  const busy = Boolean(state.view && state.view.busy)
  useEffect(() => {
    alive.current = true
    load.current()
    return () => { alive.current = false }
  }, [])
  useEffect(() => {
    const timer = setInterval(() => load.current(), busy ? MODELS_BUSY_POLL_MS : MODELS_POLL_MS)
    return () => clearInterval(timer)
  }, [busy])
  const phase = state.view && state.view.chain ? state.view.chain.phase : null
  useEffect(() => {
    if (phase === 'done' && lastPhase.current && lastPhase.current !== 'done' && onDone) onDone()
    lastPhase.current = phase
  }, [phase])
  const send = (body) => {
    setPending(true)
    setRefusal(null)
    postModels(fetchImpl, body).then((answer) => {
      if (!alive.current) return
      setPending(false)
      if (answer && answer.view) setState({ view: answer.view, error: null })
      if (answer && answer.result && !answer.result.ok && answer.result.problem) setRefusal(answer.result.problem)
    }, (error) => {
      if (!alive.current) return
      setPending(false)
      setState((previous) => ({ view: previous.view, error: (error && error.code) || 'network' }))
    })
  }
  return { view: state.view, error: state.error, pending, refusal, reload: () => load.current(), send }
}

/**
 * Copying to the clipboard, with what became of the last copy: { state, copy }.
 *   state  null | 'copied' | 'failed'; goes back to null by itself after SAVED_NOTE_MS
 *   copy   put a text on the clipboard; returns the promise of whether it arrived
 * @param {(text: string) => Promise<boolean>} [copyImpl] replaces the clipboard in tests
 */
function useCopy(copyImpl) {
  const [state, setState] = useState(null)
  const alive = useRef(true)
  useEffect(() => {
    alive.current = true
    return () => { alive.current = false }
  }, [])
  useEffect(() => {
    if (state === null) return undefined
    const timer = setTimeout(() => setState(null), SAVED_NOTE_MS)
    return () => clearTimeout(timer)
  }, [state])
  const copy = (text) => Promise.resolve((copyImpl || copyText)(text)).then(
    (copied) => {
      if (alive.current) setState(copied ? 'copied' : 'failed')
      return Boolean(copied)
    },
    () => {
      if (alive.current) setState('failed')
      return false
    },
  )
  return { state, copy }
}

/**
 * Sending a feedback report, with what became of the last one: { phase, code, send }.
 *   phase  'ready' | 'sending' | 'sent' | 'failed'
 *   code   why the last one failed ('HTTP 429', 'timeout', 'network', ...), or null
 *   send   post a report (model/feedback.cjs payload()); returns the promise of whether it was taken.
 *          A second call while one is on its way does nothing and answers false.
 * @param {string} endpoint the receiver's address
 * @param {Function} [fetchImpl] replaces the browser's fetch in tests and in the preview
 */
function useSend(endpoint, fetchImpl) {
  const [state, setState] = useState({ phase: 'ready', code: null })
  const alive = useRef(true)
  const busy = useRef(false)
  useEffect(() => {
    alive.current = true
    return () => { alive.current = false }
  }, [])
  const send = (report) => {
    if (busy.current || !endpoint) return Promise.resolve(false)
    busy.current = true
    setState({ phase: 'sending', code: null })
    return sendFeedback(fetchImpl || ((...args) => fetch(...args)), endpoint, report).then(
      () => {
        busy.current = false
        if (alive.current) setState({ phase: 'sent', code: null })
        return true
      },
      (error) => {
        busy.current = false
        if (alive.current) setState({ phase: 'failed', code: (error && error.code) || 'network' })
        return false
      },
    )
  }
  return { phase: state.phase, code: state.code, send }
}

/**
 * One trial recall at a time, with what became of the last: { state, answer, code, start }.
 *   state   'idle' | 'busy' | 'done' | 'failed'
 *   answer  the host half's answer while `state` is 'done'
 *   code    why it failed ('unavailable', 'unsupported', 'no-recall', 'failed', 'network'), or null
 *   start   try a sentence; a second call while one is on its way does nothing
 * What became of a trial is also handed to `remember`, so that the page can keep it while a person
 * looks at another tab; `saved` is what it kept.
 * @param {(query: string) => Promise<object>} run asks the host half (the panel passes net.cjs tryRecall)
 * @param {{ state: string, answer: object | null, code: string | null }} [saved]
 * @param {(result: { state: string, answer: object | null, code: string | null }) => void} [remember]
 */
function useTrial(run, saved, remember) {
  const [result, setResult] = useState(saved || { state: 'idle', answer: null, code: null })
  const busy = useRef(false)
  const start = (query) => {
    if (busy.current) return Promise.resolve(false)
    busy.current = true
    setResult({ state: 'busy', answer: null, code: null })
    const finish = (next) => {
      busy.current = false
      setResult(next)
      if (remember) remember(next)
      return next.state === 'done'
    }
    let asked
    try {
      asked = Promise.resolve(run(query))
    } catch (error) {
      asked = Promise.reject(error)
    }
    return asked.then(
      (answer) => {
        if (answer && answer.ok === true) return finish({ state: 'done', answer, code: null })
        return finish({ state: 'failed', answer: null, code: answer && typeof answer.code === 'string' ? answer.code : 'failed' })
      },
      // A refusal of the route reads as a failed lookup; a call that did not arrive as a network error.
      (error) => finish({ state: 'failed', answer: null, code: error && typeof error.code === 'string' && error.code.indexOf('HTTP') === 0 ? 'failed' : 'network' }),
    )
  }
  return { state: result.state, answer: result.answer, code: result.code, start }
}

/**
 * The core memory and the owner's marks: { phase, answer, code, busy, errors, reload, refreshSoon, mark }.
 *   phase    'idle' (nothing asked yet) | 'loading' | 'done' | 'failed'
 *   answer   the core route's answer while `phase` is 'done'; kept on screen while it is read again
 *   code     why the last read failed ('off', 'unavailable', 'unsupported', 'failed'), or null
 *   busy     { [key]: true } for each memory whose mark is on its way
 *   errors   { [key]: 'unknown' | 'failed' } for each memory whose last mark did not go through
 *   reload   read again; an older answer never replaces a newer one
 *   refreshSoon  read once a moment later (the gateway restarts after a save)
 *   mark     (key, { source, id, mark }) send one mark; after an ok one the list is read again. A second call
 *            for a key that is busy does nothing and answers false. The list stays as it was when it fails.
 * The page asks for the first read when `active` becomes true (the Retrieval tab is shown), and again each
 * time it does. The page keeps this state so that the panel and the recall trial share it.
 */
function useCore(fetchImpl, active) {
  const [state, setState] = useState(() => ({ phase: 'idle', answer: null, code: null, busy: {}, errors: {} }))
  const alive = useRef(true)
  const ticket = useRef(0)
  const inflight = useRef({})
  const load = useRef(null)
  const without = (map, key) => {
    const rest = Object.assign({}, map)
    delete rest[key]
    return rest
  }
  load.current = () => {
    const mine = ticket.current + 1
    ticket.current = mine
    setState((previous) => (previous.answer ? previous : Object.assign({}, previous, { phase: 'loading', code: null })))
    return fetchCore(fetchImpl).then(
      (answer) => (answer && answer.ok === true
        ? { phase: 'done', answer, code: null }
        : { phase: 'failed', answer: null, code: answer && typeof answer.code === 'string' ? answer.code : 'failed' }),
      () => ({ phase: 'failed', answer: null, code: 'failed' }),
    ).then((next) => {
      if (alive.current && ticket.current === mine) setState((previous) => Object.assign({}, previous, next))
    })
  }
  useEffect(() => {
    alive.current = true
    return () => { alive.current = false }
  }, [])
  useEffect(() => {
    if (active) load.current()
  }, [active])
  const mark = (key, body) => {
    if (inflight.current[key]) return Promise.resolve(false)
    inflight.current[key] = true
    setState((previous) => Object.assign({}, previous, { busy: Object.assign({}, previous.busy, { [key]: true }), errors: without(previous.errors, key) }))
    const finish = (code) => {
      delete inflight.current[key]
      if (!alive.current) return
      setState((previous) => Object.assign({}, previous, {
        busy: without(previous.busy, key),
        errors: code ? Object.assign({}, previous.errors, { [key]: code }) : previous.errors,
      }))
    }
    return postCore(fetchImpl, body).then(
      (answer) => {
        if (answer && answer.ok === true) return load.current().then(() => { finish(null); return true })
        finish(answer && typeof answer.code === 'string' ? answer.code : 'failed')
        return false
      },
      () => {
        finish('failed')
        return false
      },
    )
  }
  return {
    phase: state.phase,
    answer: state.answer,
    code: state.code,
    busy: state.busy,
    errors: state.errors,
    reload: () => load.current(),
    refreshSoon: () => setTimeout(() => { if (alive.current) load.current() }, 1500),
    mark,
  }
}

const IDLE_DETAIL = { phase: 'idle', memory: null, code: null }
const IDLE_SAVE = { phase: 'idle', code: null }
const NO_DRAFT = { cues: [], input: '' }
const IDLE_MARK = { phase: 'idle', code: null }

/**
 * The stored memories of the Memories tab: one page of the list, the one memory that is open and the draft of its cues.
 *   phase    'idle' (nothing asked yet) | 'loading' | 'done' | 'failed'
 *   answer   the list answer while `phase` is 'done'; kept on screen while the next page is read
 *   code     why the last read failed ('unavailable', 'unsupported', 'failed'), or null
 *   text     what is typed in the search box; query, source, offset are what the list shows now
 *   open     null, or { key, source, id } of the memory that is open (one at a time)
 *   detail   { phase: 'idle' | 'loading' | 'done' | 'failed', memory, code } of the open memory's whole text
 *   edit     { cues, input }: the draft of the open memory's cues and the cue being typed
 *   save     { phase: 'idle' | 'saving' | 'saved' | 'failed', code } of the last save of the cues
 *   mark     { phase: 'idle' | 'working' | 'failed', code } of the last try to take the "replaced" mark off the open memory
 * Calls: setText, search, clear, setSource, goTo(offset), reload, toggle(row), setInput, add, remove(index), revert, saveCues, unmark.
 * The list is read when `active` first becomes true and after a search, a page change, a store change or reload();
 * it is not polled. An older answer never replaces a newer one. A new read of the list closes the open memory.
 * `noteMs` is how long "saved" stays. The page keeps this state so that looking at another tab loses nothing.
 */
function useMemories(fetchImpl, active, noteMs) {
  const [state, setState] = useState(() => ({
    phase: 'idle', answer: null, code: null, text: '', query: '', source: null, offset: 0, open: null, detail: IDLE_DETAIL, edit: NO_DRAFT, save: IDLE_SAVE, mark: IDLE_MARK,
  }))
  const alive = useRef(true)
  const latest = useRef(null)
  if (latest.current === null) latest.current = state
  const listTicket = useRef(0)
  const detailTicket = useRef(0)
  const saving = useRef(false)
  const unmarking = useRef(false)
  const started = useRef(false)
  const note = useRef(null)
  const load = useRef(null)
  const patch = (changes) => {
    latest.current = Object.assign({}, latest.current, typeof changes === 'function' ? changes(latest.current) : changes)
    if (alive.current) setState(latest.current)
  }
  const failure = (answer) => (answer && typeof answer.code === 'string' ? answer.code : 'failed')
  load.current = (next) => {
    const mine = listTicket.current + 1
    listTicket.current = mine
    detailTicket.current += 1
    const view = Object.assign({ query: latest.current.query, source: latest.current.source, offset: latest.current.offset }, next)
    patch({ phase: 'loading', code: null, query: view.query, source: view.source, offset: view.offset, open: null, detail: IDLE_DETAIL, edit: NO_DRAFT, save: IDLE_SAVE, mark: IDLE_MARK })
    return fetchMemories(fetchImpl, listBody(view)).then(
      (answer) => (answer && answer.ok === true ? { phase: 'done', answer, code: null } : { phase: 'failed', answer: null, code: failure(answer) }),
      () => ({ phase: 'failed', answer: null, code: 'failed' }),
    ).then((result) => {
      if (listTicket.current === mine) patch(result)
    })
  }
  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
      if (note.current !== null) clearTimeout(note.current)
    }
  }, [])
  useEffect(() => {
    if (active && !started.current) {
      started.current = true
      load.current({})
    }
  }, [active])

  const editable = () => latest.current.open !== null && latest.current.detail.phase === 'done' && !saving.current
  const edited = (draft) => {
    patch({ edit: draft, save: IDLE_SAVE })
    return true
  }

  const toggle = (row) => {
    if (latest.current.open && latest.current.open.key === row.key) {
      detailTicket.current += 1
      patch({ open: null, detail: IDLE_DETAIL, edit: NO_DRAFT, save: IDLE_SAVE, mark: IDLE_MARK })
      return
    }
    const mine = detailTicket.current + 1
    detailTicket.current = mine
    patch({ open: { key: row.key, source: row.source, id: row.id }, detail: { phase: 'loading', memory: null, code: null }, edit: { cues: row.cues.slice(), input: '' }, save: IDLE_SAVE, mark: IDLE_MARK })
    fetchMemory(fetchImpl, { source: row.source, id: row.id }).then(
      (answer) => (answer && answer.ok === true && answer.memory !== null && typeof answer.memory === 'object'
        ? { phase: 'done', memory: answer.memory, code: null }
        : { phase: 'failed', memory: null, code: failure(answer) }),
      () => ({ phase: 'failed', memory: null, code: 'failed' }),
    ).then((result) => {
      if (detailTicket.current !== mine) return
      patch((previous) => ({ detail: result, edit: result.phase === 'done' ? { cues: storedCues(result.memory), input: '' } : previous.edit }))
    })
  }

  const save = () => {
    const now = latest.current
    if (!editable() || !keepsCues(now.answer, now.open.source) || !canSave(storedCues(now.detail.memory), now.edit.cues)) return Promise.resolve(false)
    const target = now.open
    saving.current = true
    patch({ save: { phase: 'saving', code: null } })
    const finish = (result) => {
      saving.current = false
      const here = latest.current.open !== null && latest.current.open.key === target.key
      if (result.ok) {
        const stored = result.cues
        patch((previous) => Object.assign({ answer: withCues(previous.answer, target.key, stored) }, here ? {
          detail: { phase: 'done', memory: Object.assign({}, previous.detail.memory, { cues: stored }), code: null },
          edit: { cues: stored, input: previous.edit.input },
          save: { phase: 'saved', code: null },
        } : {}))
        if (here) {
          if (note.current !== null) clearTimeout(note.current)
          note.current = setTimeout(() => { patch((previous) => (previous.save.phase === 'saved' ? { save: IDLE_SAVE } : {})) }, typeof noteMs === 'number' ? noteMs : SAVED_NOTE_MS)
        }
        return true
      }
      if (here) patch({ save: { phase: 'failed', code: result.code } })
      return false
    }
    return postCues(fetchImpl, { source: target.source, id: target.id, cues: now.edit.cues }).then(
      (answer) => finish(answer && answer.ok === true && Array.isArray(answer.cues) ? { ok: true, cues: storedCues(answer) } : { ok: false, code: failure(answer) }),
      () => finish({ ok: false, code: 'failed' }),
    )
  }

  // Takes the mark "replaced by a newer memory" off the open memory (the stored one says it has it). The row, the open memory and
  // its tag show it at once; the list is not read again. A failure keeps the mark and says why.
  const unmark = () => {
    const now = latest.current
    if (now.open === null || now.detail.phase !== 'done' || unmarking.current || !isReplaced(now.detail.memory && now.detail.memory.fields)) return Promise.resolve(false)
    const target = now.open
    unmarking.current = true
    patch({ mark: { phase: 'working', code: null } })
    const finish = (result) => {
      unmarking.current = false
      const here = latest.current.open !== null && latest.current.open.key === target.key
      if (result.ok) {
        patch((previous) => Object.assign({ answer: withoutReplaced(previous.answer, target.key) }, here ? {
          detail: { phase: 'done', memory: withoutMark(previous.detail.memory), code: null },
          mark: IDLE_MARK,
        } : {}))
        return true
      }
      if (here) patch({ mark: { phase: 'failed', code: result.code } })
      return false
    }
    return postReplaced(fetchImpl, { source: target.source, id: target.id }).then(
      (answer) => finish(answer && answer.ok === true ? { ok: true } : { ok: false, code: failure(answer) }),
      () => finish({ ok: false, code: 'failed' }),
    )
  }

  return {
    phase: state.phase,
    answer: state.answer,
    code: state.code,
    text: state.text,
    query: state.query,
    source: state.source,
    offset: state.offset,
    open: state.open,
    detail: state.detail,
    edit: state.edit,
    save: state.save,
    mark: state.mark,
    setText: (text) => patch({ text }),
    search: () => {
      const query = searchText(latest.current.text)
      if (query === null) return Promise.resolve(false)
      return load.current({ query, offset: 0 }).then(() => true)
    },
    clear: () => {
      patch({ text: '' })
      return load.current({ query: '', offset: 0 })
    },
    setSource: (source) => load.current({ source: typeof source === 'string' && source !== '' ? source : null, offset: 0 }),
    goTo: (offset) => (Number.isInteger(offset) && offset >= 0 ? load.current({ offset }) : Promise.resolve()),
    reload: () => load.current({}),
    toggle,
    setInput: (input) => (editable() ? edited({ cues: latest.current.edit.cues, input }) : false),
    add: () => {
      if (!editable()) return false
      const next = addCue(latest.current.edit.cues, latest.current.edit.input)
      edited({ cues: next.cues, input: next.input })
      return next.added
    },
    remove: (index) => (editable() ? edited({ cues: removeCue(latest.current.edit.cues, index), input: latest.current.edit.input }) : false),
    revert: () => (editable() ? edited({ cues: storedCues(latest.current.detail.memory), input: '' }) : false),
    saveCues: save,
    unmark,
  }
}

module.exports = { useChangelog, useStatus, useModels, useCopy, useSend, useTrial, useCore, useMemories }
