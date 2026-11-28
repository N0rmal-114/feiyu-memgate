'use strict'
// Core memory (Retrieval tab): the few memories the model is given at the start of every conversation, why
// each is there, what did not fit and what the owner took out, each with its one button. It shows what the
// host half's core route last answered (the saved state, not the draft of the form above it). The state
// and the marks are kept by the page (hooks.cjs useCore, `core` below) so that the recall trial can add a
// memory to it too; this file only draws them and passes the presses on. It changes nothing by itself.

const { h } = require('../react.cjs')
const { emptyKey, errorKey, howKey, isEmpty, rowErrorKey, rows, summary } = require('../model/core.cjs')
const { Button, Tag } = require('../kit/controls.cjs')
const { Group, Notice } = require('../kit/layout.cjs')

/**
 * One memory, with the button that takes it out or puts it back.
 * @param {{ t: Function, row: object, restore?: boolean, busy: boolean, error?: string,
 *   onMark: (row: object) => void }} props `row` is one of model/core.cjs rows(); `restore` makes the button
 *   say "Put back" (a memory the owner took out); `error` is the code of the last change that failed.
 */
function CoreRow(props) {
  const { t, row, busy, error } = props
  const how = howKey(row.how)
  return h('li', { className: 'fmg-core__row' },
    h('div', { className: 'fmg-core__body' },
      h('p', { className: 'fmg-core__text' }, row.text === null ? t('core.gone') : row.text),
      row.date || how ? h('div', { className: 'fmg-core__facts' },
        row.date ? h('span', null, row.date) : null,
        how ? h(Tag, { tone: row.how === 'added' ? 'sea' : undefined }, t(how)) : null) : null,
      error ? h('p', { className: 'fmg-row__error', role: 'alert' }, t(rowErrorKey(error))) : null),
    h('div', { className: 'fmg-actions' },
      h(Button, { disabled: busy, onClick: () => props.onMark(row) }, t(props.restore ? 'core.restore' : 'core.takeOut'))))
}

/**
 * @param {{ t: Function, core: { phase: string, answer: object | null, code: string | null, busy: object,
 *   errors: object, reload: () => void, mark: (key: string, body: object) => void } }} props `core` is what
 *   the page's useCore hands out.
 */
function CorePanel(props) {
  const { t, core } = props
  const retry = (key) => h('div', { key, className: 'fmg-actions' }, h(Button, { onClick: core.reload }, t('core.retry')))
  let body
  if (core.phase !== 'failed' && !core.answer) {
    body = h('p', { className: 'fmg-note', role: 'status' }, t('core.loading'))
  } else if (core.phase === 'failed') {
    // A reason that is news is a status; a failure is an alert. The ones that may pass by themselves have a retry.
    if (core.code === 'off') body = h('p', { className: 'fmg-note', role: 'status' }, t(errorKey('off')))
    else if (core.code === 'unavailable') body = [h('p', { key: 'say', className: 'fmg-note', role: 'status' }, t(errorKey('unavailable'))), retry('retry')]
    else if (core.code === 'unsupported') body = h(Notice, { role: 'status' }, h('p', null, t(errorKey('unsupported'))))
    else body = h(Notice, { tone: 'warn', role: 'alert' }, h('p', null, t(errorKey('failed'))), retry('retry'))
  } else if (isEmpty(core.answer)) {
    body = h('p', { className: 'fmg-note', role: 'status' }, t(emptyKey(core.answer)))
  } else {
    const list = rows(core.answer)
    const count = summary(core.answer)
    const rowsOf = (key, items, restore) => h(Group, { key }, h('ul', { className: 'fmg-rows' }, items.map((row) => h(CoreRow, {
      key: row.key,
      t,
      row,
      restore,
      busy: core.busy[row.key] === true,
      error: core.errors[row.key],
      onMark: (picked) => core.mark(picked.key, { source: picked.source, id: picked.id, mark: picked.mark }),
    }))))
    body = [
      h('p', { key: 'summary', className: 'fmg-note', role: 'status' },
        t(count.count === 1 ? 'core.summaryOne' : 'core.summary', { count: count.count, characters: count.characters, budget: count.budget })),
      list.core.length ? rowsOf('core', list.core, false) : null,
      list.leftOut.length ? h('div', { key: 'left', className: 'fmg-core__part' },
        h('h5', { className: 'fmg-core__heading' }, t('core.leftOutTitle')),
        h('p', { className: 'fmg-note' }, t('core.leftOutNote', { budget: count.budget })),
        rowsOf('left', list.leftOut, false)) : null,
      list.removed.length ? h('div', { key: 'removed', className: 'fmg-core__part' },
        h('h5', { className: 'fmg-core__heading' }, t('core.removedTitle')),
        rowsOf('removed', list.removed, true)) : null,
    ]
  }
  return h('div', { className: 'fmg-core' }, body)
}

module.exports = { CoreRow, CorePanel }
