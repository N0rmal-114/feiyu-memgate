'use strict'

// Names and numbers the page agrees on with the host half: the settings namespace, the slot key,
// the routes and how often each one is polled, and the public addresses the page links to. Plain values
// only; no logic, no host modules.

const NS = 'feiyuMemgate'
const ROW_KEY = 'dsh-feiyu-memgate#feiyu-memgate'
const STATUS_ROUTE = 'feiyu-memgate/status'
const STATUS_POLL_MS = 10000
const CHANGELOG_ROUTE = 'feiyu-memgate/changelog'
// The model list: GET reads it, POST is a click (install, cancel, use, remove); src/setup.js.
const MODELS_ROUTE = 'feiyu-memgate/models'
const MODELS_POLL_MS = 10000
const MODELS_BUSY_POLL_MS = 1500
// The trial recall (Retrieval tab): POST { query }, the host half asks the gateway to explain a recall (src/plugin.js).
const TRY_ROUTE = 'feiyu-memgate/try'
// Core memory (Retrieval tab): GET reads what the model is given at the start of every conversation, POST
// { source, id, mark } is the owner's choice for one memory (src/routes.js). Asked when the tab is shown and
// after a change, not polled.
const CORE_ROUTE = 'feiyu-memgate/core'
// The stored memories (Memories tab): POST { action: 'list' | 'get' | 'cues', ... } (src/routes.js). Everything goes in
// the body, never into the address. Twenty memories to a page; the search text and the cues have the gateway's limits.
const MEMORIES_ROUTE = 'feiyu-memgate/memories'
const MEMORIES_PAGE = 20
const MEMORIES_QUERY_MAX_CHARS = 200
const MAX_CUES = 6
const MAX_CUE_CHARS = 60
// How long a sentence to try may be (the gateway's limit for a query).
const TRIAL_MAX_CHARS = 500
// The mascot's drawings: GET <ART_ROUTE><mood>.webp (src/plugin.js serves the files of client/art).
const ART_ROUTE = 'feiyu-memgate/art/'
// How long a confirmation ("Saved", "Copied") stays before it goes away.
const SAVED_NOTE_MS = 2600
// The project's feedback receiver (feedback-worker/): the address the Feedback tab posts a report to
// when a person presses Send. An empty text switches Send off and leaves the link to GitHub and the
// copy button. It is the one address outside the host that the page ever calls.
const FEEDBACK_ENDPOINT = 'https://feiyu-memgate-feedback.feiyu-memgate.workers.dev/'
// How long the page waits for the receiver before it says the report was not sent.
const FEEDBACK_TIMEOUT_MS = 15000
// The prefix of every element id the page makes, so that none can meet an id of the host's page.
const ID_PREFIX = 'feiyu-memgate'
const LINKS = {
  docs: 'https://github.com/N0rmal-114/feiyu-memgate/tree/main/plugins/dsh-feiyu-memgate#readme',
  source: 'https://github.com/N0rmal-114/feiyu-memgate',
  issues: 'https://github.com/N0rmal-114/feiyu-memgate/issues',
  // GitHub's page for a new issue; model/feedback.cjs adds the title and the text to it.
  newIssue: 'https://github.com/N0rmal-114/feiyu-memgate/issues/new',
}

module.exports = {
  NS, ROW_KEY, STATUS_ROUTE, STATUS_POLL_MS, CHANGELOG_ROUTE, MODELS_ROUTE, MODELS_POLL_MS, MODELS_BUSY_POLL_MS, TRY_ROUTE, CORE_ROUTE, TRIAL_MAX_CHARS,
  MEMORIES_ROUTE, MEMORIES_PAGE, MEMORIES_QUERY_MAX_CHARS, MAX_CUES, MAX_CUE_CHARS, ART_ROUTE, SAVED_NOTE_MS, FEEDBACK_ENDPOINT, FEEDBACK_TIMEOUT_MS, ID_PREFIX, LINKS,
}
