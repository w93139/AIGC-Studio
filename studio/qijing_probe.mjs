// Loaded only by connector.py under macOS sandbox-exec with no writes, network,
// credentials, subprocesses or native add-ons. No plugin code is copied.
import { readSync } from 'node:fs'
import { registerHooks } from 'node:module'
import { join } from 'node:path'
import { DatabaseSync } from 'node:sqlite'
import { pathToFileURL } from 'node:url'

const nodeMajor = Number(process.versions.node.split('.')[0])
if (nodeMajor < 24 || !process.permission ||
    ['fs.write','child','addons','worker'].some(key => process.permission.has(key)) ||
    (nodeMajor >= 26 && process.permission.has('net'))) {
  throw Error('Isolation required')
}

// Consume a length-delimited, de-identified input before the actual MCP session.
// Blocking reads request exactly the bootstrap bytes, never the first MCP frame.
function take(length) {
  const buf = Buffer.alloc(length)
  for (let offset = 0; offset < length;) {
    const n = readSync(0, buf, offset, length - offset)
    if (!n) throw Error('Incomplete input')
    offset += n
  }
  return buf
}
const length = take(4).readUInt32BE()
if (length > 2 ** 21) throw Error('Input too large')
const rows = JSON.parse(take(length).toString('utf8'))
const at = name => pathToFileURL(join(process.argv[2], name)).href
const entry = at('server.mjs')
const store = at('lib/store.mjs')
const bridge = at('lib/bridge.mjs')

// Load class definitions to reuse the installed recent() query, never its
// constructor. SQLite is in memory, with synthetic run and version identifiers.
const original = await import(store)
const db = new DatabaseSync(':memory:')
db.exec('PRAGMA temp_store=MEMORY; CREATE TABLE runs (id, seq, data)')
const add = db.prepare('INSERT INTO runs VALUES (?, ?, ?)')
rows.slice(0, 10).forEach((row, i) => add.run(row.id, -i, JSON.stringify(row)))
db.exec('PRAGMA query_only=ON')
class ReadOnlyStore {
  recent(query) {
    if (query !== undefined) throw Error('No history filters')
    return original.Store.prototype.recent.call({db})
  }
}

// The actual server owns protocol negotiation, tools/list, schema defaults and
// the no-argument history route. All imports get the inert store and bridge,
// including imports in transitive modules rather than only the entry point.
// The OS sandbox denies all file writes and network even on interface changes.
const local = Symbol.for('studio.local.readonly')
globalThis[local] = {Store: ReadOnlyStore, progressRow: original.progressRow}
const replacements = new Map([
  [store, "export const {Store,progressRow}=globalThis[Symbol.for('studio.local.readonly')]"],
  [bridge, "export class Bridge {}; export const ORIGIN=''; export function mediaUrl(){throw Error('Disabled')}"]
])
registerHooks({
  resolve(id, context, next) {
    const resolved = next(id, context)
    if (!replacements.has(resolved.url)) return resolved
    return {shortCircuit:true, url:'data:text/javascript,' + encodeURIComponent(replacements.get(resolved.url))}
  }
})

// A separate prelude keeps the installed local cost function distinct from
// advertised MCP tools. A changed or absent function must not suppress discovery.
let charges = null
try {
  const { budgetUsage } = await import(at('lib/generate.mjs'))
  const check = (totalCredits, jobs, spent, reserved) => {
    const result = budgetUsage({initial:1, usage:{totalCredits}, jobs})
    return result.spent === spent && result.reserved === reserved
  }
  const basic = check(0, [], 0, 0) && check(10, [], 9, 0) && check(2, [
    {key:'paid', phase:'done', estimated:4, reserve:8},
    {key:'held', phase:'pending', estimated:8, reserve:11},
    {key:'retired', phase:'retired', estimated:10, reserve:5}
  ], 4, 11)
  const hasReceipts = rows.some(row => row.jobs.some(job => job.settlement))
  const settlements = !hasReceipts || check(1, [
    {key:'waiting', phase:'saving', settlement:{phase:'done'}, estimated:5, reserve:9},
    {key:'charged', phase:'failed', settlement:{phase:'failed'}, chargedCancellation:true, estimated:4, reserve:7},
    {key:'partial', phase:'failed', settlement:{phase:'failed'}, sourceHash:'present',
      estimated:10, upscaleEstimate:2, reserve:12}
  ], 17, 0)
  if (basic && settlements) {
    charges = rows.map(row => {
      const {spent,reserved} = budgetUsage(row)
      return [spent,reserved]
    })
  }
} catch {}
process.stdout.write(JSON.stringify({charges}) + '\n')
await import(entry)
