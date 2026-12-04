// The browser side of the page preview (scripts/preview-client.mjs): stands in for the host.
// It gives the page script what the host would: a module loader with React in it, a translate
// function from the page's own dictionaries, a settings form, and a fetch that reaches the preview
// server's made-up routes. Everything is driven by the address:
//   ?scenario=&theme=&lang=&form=&width=&feedback=&trial=&core=&memories=   what the toolbar sets
//   &tab=features|retrieval|memories|advanced|changelog   open that tab after loading
//   &open=all                                    open every folding group of the tab
// The last two exist so that one address shows one state (a screenshot, a link in a review).
/* global React, ReactDOM */
(function () {
  'use strict'
  const query = new URLSearchParams(location.search)
  const option = (name, fallback) => query.get(name) || fallback
  const scenario = option('scenario', 'ready-local')
  const lang = option('lang', 'zh')
  const formMode = option('form', 'ready') // ready | readonly | loading | unavailable
  const width = option('width', '')
  const feedbackMode = option('feedback', 'shipped') // shipped | link | direct | fails | busy
  const trialMode = option('trial', 'found') // found | empty | unsupported | norecall | fails | excerpt
  const coreMode = option('core', 'some') // off | empty | some | leftout | own | unsupported | failed
  const memoriesMode = option('memories', 'some') // some | several | few | empty | unsupported | unavailable | failed | savefails

  if (option('theme', 'light') === 'dark') document.body.setAttribute('data-ds-dark-theme', '')

  // ---- the toolbar: every control rewrites the address and reloads
  const bar = document.querySelector('.preview-bar')
  const control = (name, label, values, current) => {
    const select = document.createElement('select')
    for (const [value, text] of values) {
      const item = document.createElement('option')
      item.value = value
      item.textContent = text
      item.selected = value === current
      select.appendChild(item)
    }
    select.addEventListener('change', () => {
      query.set(name, select.value)
      location.search = query.toString()
    })
    const wrap = document.createElement('label')
    wrap.append(label, select)
    bar.appendChild(wrap)
  }
  control('scenario', 'Scenario', window.PREVIEW_SCENARIOS, scenario)
  control('theme', 'Theme', [['light', 'light'], ['dark', 'dark']], option('theme', 'light'))
  control('lang', 'Language', [['zh', '中文'], ['en', 'English']], lang)
  control('form', 'Settings form', [['ready', 'ready'], ['readonly', 'read-only'], ['loading', 'loading'], ['unavailable', 'unavailable']], formMode)
  control('width', 'Column', [['', 'full'], ['640', '640px'], ['380', '380px']], width)
  control('feedback', 'Feedback', [['shipped', 'as shipped'], ['link', 'no receiver'], ['direct', 'made-up receiver takes it'], ['fails', 'made-up receiver fails'], ['busy', 'made-up receiver is busy']], feedbackMode)
  control('trial', 'Recall trial', [['found', 'finds memories'], ['empty', 'finds nothing'], ['unsupported', 'gateway too old'], ['norecall', 'no recall for the sentence'], ['fails', 'lookup fails'], ['excerpt', 'long memories as excerpts']], trialMode)
  control('core', 'Core memory', [['some', 'some, picked and added (rule on)'], ['leftout', 'some do not fit'], ['own', 'only the ones you added'], ['empty', 'nothing yet (rule off)'], ['off', 'switched off'], ['unsupported', 'gateway without it'], ['failed', 'read fails']], coreMode)
  control('memories', 'Stored memories', [['some', 'one store, a long list'], ['several', 'two stores (one keeps no cues)'], ['few', 'three memories'], ['empty', 'nothing stored'], ['unavailable', 'memory not ready'], ['unsupported', 'gateway without it'], ['failed', 'read fails'], ['savefails', 'saving the cues fails']], memoriesMode)
  if (width) document.querySelector('.host-column').style.maxWidth = width + 'px'

  // ---- the page script, loaded the way the host loads it
  const page = window.PREVIEW_RECORD.factory((id) => {
    if (id === 'react') return React
    throw new Error('not in the shared module table: ' + id)
  })
  const dictionary = page.internals.dictionaries()[lang]
  const t = (key, params) => {
    const template = dictionary[key]
    if (template === undefined) return key
    return template.replace(/\{(\w+)\}/g, (match, name) => (params && name in params ? String(params[name]) : match))
  }
  // What apply() does in a host, minus the slot registration: the stylesheet.
  page.internals.installStyles(document)

  // ---- a settings form that keeps its values in this page
  const form = {
    state: { status: formMode === 'readonly' ? 'ready' : formMode, value: {}, base: {}, user: {}, revision: 1, writable: formMode !== 'readonly' },
    async mutate(ops) {
      await new Promise((resolve) => setTimeout(resolve, 400))
      const next = JSON.parse(JSON.stringify(form.state))
      for (const op of ops) {
        const [group, key] = op.path
        for (const part of [next.value, next.user]) {
          if (op.op === 'set') (part[group] = part[group] || {})[key] = op.value
          else if (part[group]) delete part[group][key]
        }
      }
      next.revision += 1
      form.state = next
      render()
      return true
    },
  }
  form.state.value = JSON.parse(JSON.stringify(window.PREVIEW_USER_SETTINGS))
  form.state.user = JSON.parse(JSON.stringify(window.PREVIEW_USER_SETTINGS))

  const routed = (route, init) => fetch(route + '?scenario=' + encodeURIComponent(scenario) + '&trial=' + encodeURIComponent(trialMode) + '&core=' + encodeURIComponent(coreMode) + '&memories=' + encodeURIComponent(memoriesMode), init)
  const root = ReactDOM.createRoot(document.getElementById('slot'))
  function render() {
    // "As shipped" leaves the address to the package (constants.cjs FEEDBACK_ENDPOINT): a real
    // receiver if it names one, and Send then really sends. The other choices never leave this computer.
    const feedback = feedbackMode === 'shipped' ? undefined
      : { endpoint: feedbackMode === 'link' ? '' : location.origin + '/preview-feedback?mode=' + feedbackMode }
    root.render(React.createElement(page.internals.SettingsPage, { view: 'page', translate: t, form: formMode === 'unavailable' ? undefined : form, fetch: routed, feedback }))
  }
  render()

  // ---- ?tab= and ?open=: click what a person would click, once the page is drawn
  const wanted = option('tab', '')
  if (wanted) {
    setTimeout(() => {
      const tab = document.getElementById('feiyu-memgate-tab-' + wanted)
      if (tab) tab.click()
      if (option('open', '') === 'all') {
        setTimeout(() => document.querySelectorAll('.fmg-fold__head[aria-expanded="false"]').forEach((head) => head.click()), 50)
      }
    }, 50)
  }
})()
