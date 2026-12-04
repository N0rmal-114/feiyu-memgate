'use strict'
// The Memories tab: what the gateway has stored, paged through twenty at a time, searchable. Pressing a row opens it
// in place (one at a time): the whole text, its type and event date, the editor of its recall cues and, when core
// memory is on, the button that adds it there. It changes nothing by itself: the state (the list, the open memory, the
// draft of its cues) is kept by the page (hooks.cjs useMemories, `memories` below) and this file only draws it and
// passes the presses on. Nothing here edits a memory's text or deletes one: the gateway has no way to.

const { h } = require('../react.cjs')
const { ID_PREFIX, MAX_CUE_CHARS, MAX_CUES, MEMORIES_QUERY_MAX_CHARS } = require('../constants.cjs')
const { canAdd, holds, keyOf, rowErrorKey } = require('../model/core.cjs')
const {
  canAddCue, canSave, canSearch, cueCountKey, cueErrorKey, detail: detailOf, detailErrorKey, emptyKey, errorKey, isFull, isReplaced, keepsCues, multiStore,
  paging, replacedErrorKey, rows, storeLabel, stores, storedCues, summaryOf,
} = require('../model/memories.cjs')
const { Button, Select, Tag, TextInput } = require('../kit/controls.cjs')
const { Icon } = require('../kit/icons.cjs')
const { Group, Notice } = require('../kit/layout.cjs')

/**
 * The editor of the recall cues of the open memory: the cues as chips that can be removed, a box to add one, Save and
 * Revert. `memories.edit` is the draft; what is stored is the cues of the memory that was read. While a save is on its
 * way every control is off; a failed one says why on one line and keeps the draft.
 */
function CueEditor(props) {
  const { t, memories } = props
  const stored = storedCues(memories.detail.memory)
  const draft = memories.edit.cues
  const saving = memories.save.phase === 'saving'
  const changed = canSave(stored, draft)
  const add = () => memories.add()
  return h('div', { className: 'fmg-cues' },
    h('p', { className: 'fmg-note' }, t('memories.cues.about')),
    draft.length
      ? h('ul', { className: 'fmg-chips' }, draft.map((cue, index) => h('li', { key: index + '\n' + cue, className: 'fmg-chip' },
        h('span', { className: 'fmg-chip__text' }, cue),
        h('button', {
          type: 'button', className: 'fmg-chip__remove', 'aria-label': t('memories.cues.remove', { cue }), disabled: saving || undefined,
          onClick: () => memories.remove(index),
        }, h(Icon, { name: 'close', size: 12 })))))
      : h('p', { className: 'fmg-note' }, t('memories.cues.none')),
    h('form', { className: 'fmg-mem__add', onSubmit: (event) => { if (event && event.preventDefault) event.preventDefault(); add() } },
      h(TextInput, {
        id: ID_PREFIX + '-memories-cue', value: memories.edit.input, maxLength: MAX_CUE_CHARS, label: t('memories.cues.addLabel'),
        placeholder: t('memories.cues.addPlaceholder'), disabled: saving, onChange: memories.setInput,
      }),
      h(Button, { disabled: saving || !canAddCue(draft, memories.edit.input), onClick: add }, t('memories.cues.add'))),
    isFull(draft) ? h('p', { className: 'fmg-note' }, t('memories.cues.full', { max: MAX_CUES })) : null,
    h('div', { className: 'fmg-actions' },
      h(Button, { variant: 'primary', disabled: saving || !changed, onClick: () => memories.saveCues() }, t(saving ? 'memories.cues.saving' : 'memories.cues.save')),
      h(Button, { disabled: saving || !changed, onClick: () => memories.revert() }, t('memories.cues.revert')),
      memories.save.phase === 'saved' ? h('span', { className: 'fmg-note', role: 'status' }, t('memories.cues.saved')) : null),
    memories.save.phase === 'failed' ? h('p', { className: 'fmg-row__error', role: 'alert' }, t(cueErrorKey(memories.save.code))) : null)
}

/**
 * What an open memory that a newer one replaces shows: its tag, a sentence that says what the mark means and the one
 * control, which takes the mark off (only once the stored memory has been read). A failed try says why on one line.
 */
function ReplacedMark(props) {
  const { t, memories, readable } = props
  const mark = memories.mark || { phase: 'idle', code: null }
  const working = mark.phase === 'working'
  return h('div', null,
    h('div', { className: 'fmg-actions' },
      h(Tag, null, t('memories.replaced')),
      readable ? h(Button, { disabled: working, onClick: () => memories.unmark() }, t(working ? 'memories.replaced.removing' : 'memories.replaced.remove')) : null),
    h('p', { className: 'fmg-note' }, t('memories.replaced.about')),
    mark.phase === 'failed' ? h('p', { className: 'fmg-row__error', role: 'alert' }, t(replacedErrorKey(mark.code))) : null)
}

/**
 * What an open memory adds under its text: the reading of the whole text, its type and event date, the cue editor (or
 * the sentence that this store keeps none) and the core memory button.
 */
function MemoryDetail(props) {
  const { t, row, memories, core, id } = props
  const shown = detailOf(row, memories.detail.phase === 'done' ? memories.detail.memory : null)
  const phase = memories.detail.phase
  const key = keyOf(row.source, row.id)
  let action = null
  if (core && core.phase === 'done' && core.answer && canAdd(row) && !(phase === 'failed' && memories.detail.code === 'unknown')) {
    action = holds(core.answer, row.source, row.id)
      ? h(Tag, null, t('core.inCore'))
      : h(Button, { disabled: core.busy[key] === true, onClick: () => core.mark(key, { source: row.source, id: row.id, mark: 'add' }) }, t('core.add'))
  }
  const coreError = action && core.errors ? core.errors[key] : undefined
  let cues = null
  if (phase === 'done') cues = keepsCues(memories.answer, row.source) ? h(CueEditor, { t, memories }) : h('p', { className: 'fmg-note' }, t('memories.cues.notKept'))
  return h('div', { className: 'fmg-mem__detail', id },
    phase === 'loading' ? h('p', { className: 'fmg-note', role: 'status' }, t('memories.detailLoading')) : null,
    phase === 'failed' ? h('p', { className: 'fmg-row__error', role: 'alert' }, t(detailErrorKey(memories.detail.code))) : null,
    shown.facts.length ? h('div', { className: 'fmg-core__facts' }, shown.facts.map((fact) => h('span', { key: fact.key }, t(fact.key, fact.values)))) : null,
    shown.replaced ? h(ReplacedMark, { t, memories, readable: phase === 'done' }) : null,
    cues,
    action ? h('div', { className: 'fmg-actions' }, action) : null,
    coreError ? h('p', { className: 'fmg-row__error', role: 'alert' }, t(rowErrorKey(coreError))) : null)
}

/**
 * One stored memory, a button that opens and closes it. Closed it shows the text the list has (with an ellipsis when it
 * is cut), the date, the number of its cues and, with several stores, its store. Open it shows the whole text as soon
 * as it is read.
 * @param {{ t: Function, row: object, index: number, several: boolean, memories: object, core?: object }} props `row` is one
 *   of model/memories.cjs rows().
 */
function MemoryRow(props) {
  const { t, row, memories } = props
  const open = memories.open !== null && memories.open.key === row.key
  const id = ID_PREFIX + '-memory-' + props.index
  const shown = open ? detailOf(row, memories.detail.phase === 'done' ? memories.detail.memory : null) : null
  const text = shown ? shown.text + (shown.cut ? '…' : '') : row.text + (row.cut ? '…' : '')
  return h('li', { className: 'fmg-mem' },
    h('button', {
      type: 'button', className: 'fmg-mem__head', 'aria-expanded': open ? 'true' : 'false', 'aria-controls': open ? id : undefined,
      onClick: () => memories.toggle(row),
    },
    h('span', { className: 'fmg-core__text' }, text),
    h('span', { className: 'fmg-core__facts' },
      row.date ? h('span', null, row.date) : null,
      isReplaced(row.fields) ? h(Tag, null, t('memories.replaced')) : null,
      row.cueCount > 0 ? h(Tag, null, t(cueCountKey(row.cueCount), { count: row.cueCount })) : null,
      props.several ? h(Tag, null, row.source) : null)),
    open ? h(MemoryDetail, { t, row, memories, core: props.core, id }) : null)
}

/**
 * @param {{ t: Function, memories: object, core?: object }} props `memories` is what the page's useMemories hands out;
 *   `core` is the page's core memory state (hooks.cjs useCore): without a good answer of it there is no button to add
 *   a memory to core memory.
 */
function MemoriesTab(props) {
  const { t, memories, core } = props
  const retry = h('div', { key: 'retry', className: 'fmg-actions' }, h(Button, { onClick: () => memories.reload() }, t('memories.retry')))
  let body
  if (memories.phase !== 'failed' && !memories.answer) {
    body = h('p', { className: 'fmg-note', role: 'status' }, t('memories.loading'))
  } else if (memories.phase === 'failed') {
    // News that can wait is a status; a failure is an alert. The ones that may pass by themselves have a retry.
    if (memories.code === 'unavailable') body = [h('p', { key: 'say', className: 'fmg-note', role: 'status' }, t(errorKey('unavailable'))), retry]
    else if (memories.code === 'unsupported') body = h(Notice, { role: 'status' }, h('p', null, t(errorKey('unsupported'))))
    else body = h(Notice, { tone: 'warn', role: 'alert' }, h('p', null, t(errorKey('failed'))), retry)
  } else {
    const answer = memories.answer
    const loading = memories.phase === 'loading'
    const searching = memories.query !== ''
    const list = rows(answer)
    const summary = summaryOf(answer, searching)
    const page = paging(answer, loading)
    const go = () => { if (!loading && canSearch(memories.text)) memories.search() }
    const several = multiStore(answer)
    body = [
      h('form', { key: 'search', className: 'fmg-mem__search', onSubmit: (event) => { if (event && event.preventDefault) event.preventDefault(); go() } },
        h(TextInput, {
          id: ID_PREFIX + '-memories-search', value: memories.text, maxLength: MEMORIES_QUERY_MAX_CHARS, label: t('memories.searchLabel'),
          placeholder: t('memories.searchPlaceholder'), onChange: memories.setText,
        }),
        h(Button, { variant: 'primary', disabled: loading || !canSearch(memories.text), onClick: go }, t('memories.search')),
        searching ? h(Button, { variant: 'text', onClick: () => memories.clear() }, t('memories.clear')) : null),
      h('div', { key: 'summary', className: 'fmg-mem__summary' },
        page.total > 0 ? h('p', { className: 'fmg-note', role: 'status' }, t(summary.key, summary.values)) : null,
        several ? h(Select, {
          id: ID_PREFIX + '-memories-store', value: memories.source || '', label: t('memories.storeLabel'), disabled: loading,
          options: [{ value: '', label: t('memories.allStores') }].concat(stores(answer).map((store) => ({ value: store.source, label: storeLabel(store) }))),
          onChange: (value) => memories.setSource(value),
        }) : null),
      page.total === 0 ? h('p', { key: 'empty', className: 'fmg-note', role: 'status' }, t(emptyKey(searching))) : null,
      list.length ? h(Group, { key: 'list' }, h('ul', { className: 'fmg-rows' }, list.map((row, index) => h(MemoryRow, { key: row.key, t, row, index, several, memories, core })))) : null,
      page.total > 0 ? h('div', { key: 'pager', className: 'fmg-mem__pager' },
        h(Button, { disabled: !page.canPrev, onClick: () => memories.goTo(page.prev) }, t('memories.prev')),
        h('span', { className: 'fmg-note' }, t('memories.range', { from: page.from, to: page.to, total: page.total })),
        h(Button, { disabled: !page.canNext, onClick: () => memories.goTo(page.next) }, t('memories.next'))) : null,
    ]
  }
  return h('section', { className: 'fmg-section', 'aria-label': t('memories.title') },
    h('div', { className: 'fmg-section__head' },
      h('h4', { className: 'fmg-section__title' }, t('memories.title')),
      h('p', { className: 'fmg-note' }, t('memories.intro'))),
    body)
}

module.exports = { CueEditor, ReplacedMark, MemoryDetail, MemoryRow, MemoriesTab }
