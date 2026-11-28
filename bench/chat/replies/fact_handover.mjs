// The core block and the memory block of a hand-over, worded exactly as the plugin writes them (the fact check of
// the reply-quality evaluation, fact_plan.py).
//
//   node bench/chat/replies/fact_handover.mjs [--plugin <plugin folder>] < items.json > blocks.json
//
// stdin: a JSON list of {id, language, today, core: [{text, date}], main: [{text, date}]}
//   language  'zh' or 'en' (default 'zh')      today  "YYYY-MM-DD" (showAge is on: ages are written; none: no ages)
//   core      the memories of the core memory block      main  the memories of the automatic recall block
// stdout: {id: {core: string|null, main: string|null}}, null when the block would be empty.
//
// The wording is not written here. Both blocks are made like the plugin makes them: the memory block with
// createFormatter({ lang }) (the default tone, blockFormatter), the core block with
// createFormatter({ lang, head: CORE_HEADS[lang] }) (coreFormatter), both formatted with format(items, 0, { today }).
// CORE_HEADS is imported from src/plugin.js (it exports it for this script); createFormatter from src/block.js.
import { dirname, resolve } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

function pluginFolder(argv) {
  const at = argv.indexOf('--plugin')
  if (at >= 0 && argv[at + 1]) return resolve(argv[at + 1])
  return resolve(dirname(fileURLToPath(import.meta.url)), '..', '..', '..', 'plugins', 'dsh-feiyu-memgate')
}

function readStdin() {
  return new Promise((done, fail) => {
    const chunks = []
    process.stdin.on('data', (chunk) => chunks.push(chunk))
    process.stdin.on('end', () => done(Buffer.concat(chunks).toString('utf8')))
    process.stdin.on('error', fail)
  })
}

const asResults = (list) => (Array.isArray(list) ? list : []).map((m) => ({ text: m.text, date: m.date }))

const folder = pluginFolder(process.argv.slice(2))
const { createFormatter } = await import(pathToFileURL(resolve(folder, 'src', 'block.js')).href)
const { CORE_HEADS } = await import(pathToFileURL(resolve(folder, 'src', 'plugin.js')).href)

const formatters = new Map()
function formatterFor(kind, lang) {
  const key = `${kind}:${lang}`
  if (!formatters.has(key)) {
    formatters.set(key, createFormatter(kind === 'core' ? { lang, head: CORE_HEADS[lang] } : { lang }))
  }
  return formatters.get(key)
}

const items = JSON.parse(await readStdin())
const out = {}
for (const item of items) {
  const lang = item.language ?? 'zh'
  const options = item.today ? { today: item.today } : undefined
  const core = asResults(item.core)
  const main = asResults(item.main)
  const coreBlock = core.length ? formatterFor('core', lang).format(core, 0, options) : ''
  const mainBlock = main.length ? formatterFor('main', lang).format(main, 0, options) : ''
  out[item.id] = { core: coreBlock || null, main: mainBlock || null }
}
process.stdout.write(JSON.stringify(out) + '\n')
