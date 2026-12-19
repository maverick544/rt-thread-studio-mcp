// Usage: node read-only.mjs <trusted MCP directory> <simulation project>
// Run locally with @modelcontextprotocol/sdk 1.32.3 on Windows.
import { join, resolve } from 'node:path'
import { isDeepStrictEqual as same } from 'node:util'
import { Client } from '@modelcontextprotocol/sdk/client/index.js'
import { StdioClientTransport } from '@modelcontextprotocol/sdk/client/stdio.js'

const [, , directory, project] = process.argv
if (!directory || !project || process.argv.length !== 4) {
  console.error('Usage: node read-only.mjs <MCP directory> <simulation project>')
  process.exit(2)
}
const root = resolve(directory)
const client = new Client({ name: 'studio-readonly', version: '1.0.0' })
const transport = new StdioClientTransport({
  command: join(root, '.venv', 'Scripts', 'python.exe'),
  args: ['-I', '-B', join(root, 'server.py')],
  cwd: root,
  stderr: 'ignore'
})
let stage = 'connect'
function check(condition) {
  if (!condition) throw new Error(stage)
}
async function read(name, args) {
  stage = name
  const result = await client.callTool({ name, arguments: args })
  check(!result.isError && result.content.length === 1 && result.content[0].type === 'text')
  const data = result.structuredContent
  check(data && same(data, JSON.parse(result.content[0].text)))
  return data
}

async function run() {
  await client.connect(transport)
  stage = 'tools/list'
  const tools = new Set()
  let cursor
  do {
    const page = await client.listTools({ cursor })
    for (const tool of page.tools) tools.add(tool.name)
    cursor = page.nextCursor
  } while (cursor)
  check(['studio_projects', 'studio_read_source', 'studio_results'].every(key => tools.has(key)))
  const { projects } = await read('studio_projects', {})
  check(projects.filter(p => p.name === project).length === 1)

  const path = 'applications/led_pf9.c'
  const args = { project, path, start: 1, lines: 48 }
  const source = overrides => read('studio_read_source', { ...args, ...overrides })
  const first = await source()
  check(/^[a-f0-9]{64}$/i.test(first.sha256) && Number.isSafeInteger(first.line_count) && first.line_count > 0)
  let pages = 0, text = ''
  for (let start = 1; start != null; ) {
    const page = start === 1 ? first : await source({ start })
    const end = Math.min(start + args.lines - 1, first.line_count)
    check(page.project === project && page.path === path && page.sha256 === first.sha256)
    check(page.start === start && page.end === end && page.line_count === first.line_count)
    check(page.next_start === (end < first.line_count ? end + 1 : null))
    check(typeof page.text === 'string' && page.text.length > 0)
    check(page.text.replace(/\n$/, '').split('\n').length === end - start + 1)
    text += page.text
    pages++
    start = page.next_start
  }
  // The server hashes original disk bytes. The returned text can have normalized newlines.
  const fullPage = await source({ lines: 300 })
  check(fullPage.project === project && fullPage.path === path && fullPage.line_count === first.line_count)
  check(fullPage.start === 1 && fullPage.end === Math.min(300, first.line_count))
  check(fullPage.sha256 === first.sha256 && text.startsWith(fullPage.text))
  if (first.line_count <= 300) check(text === fullPage.text)

  stage = 'reject 301 lines'
  const bad = await client.callTool({ name: 'studio_read_source', arguments: { ...args, lines: 301 } })
  check(bad.isError === true && bad.content.some(b => b.type === 'text' && /lines.*300/.test(b.text)))
  check(same(first, await source()))

  const result = await read('studio_results', { project })
  check(result.ok === true && result.project === project && result.current_build === true && result.all_passed === true)
  const { queue, led } = result.tests
  check([queue, led].every(t => t.current_and_passed === true && Number.isSafeInteger(t.checks_passed) && t.checks_passed > 0))
  return {
    ok: true, tools: tools.size, projectMatched: true, pages, lines: first.line_count,
    stableDigest: true, textMatchesStructured: true, rejected301: true, rereadMatched: true,
    currentBuild: true, allPassed: true, queue: queue.checks_passed, led: led.checks_passed,
    checks: queue.checks_passed + led.checks_passed
  }
}

// Never print raw server data, local paths, source code, or error messages.
try {
  const summary = await run().finally(() => client.close())
  console.log(JSON.stringify(summary))
} catch {
  console.error(JSON.stringify({ ok: false, stage }))
  process.exitCode = 1
}
