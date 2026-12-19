// Exercise DeepSeek Harness's official native MCP connector without a desktop
// profile, a model, any API credentials, or changes to the host's settings.
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { existsSync, readFileSync, realpathSync } from 'node:fs'
import { isAbsolute, join, resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { Context } from '@deepseek-ai/cordis'
import { SessionDataService } from '@deepseek-ai/dsh-session-data'
import SessionProjectionRegistry from '@deepseek-ai/dsh-session-projection'
import SystemPrompt from '@deepseek-ai/dsh-system-prompt'
import ToolsService from '@deepseek-ai/dsh-tools'
import * as nativeRegistry from '@deepseek-ai/dsh-tool-registry-native'
import { McpClientHost } from '@deepseek-ai/dsh-mcp-client'

const [directory, action, project, flag] = process.argv.slice(2)
if (!directory || !isAbsolute(directory) || !/^[A-Za-z][A-Za-z0-9_-]{1,39}$/.test(project ?? '') ||
    !['--project', '--create', '--board', '--evidence'].includes(action) || process.argv.length > 6 ||
    (flag !== undefined && !(flag === '--apply' && ['--create', '--board'].includes(action)))) {
  console.error('Usage: node deepseek.mjs <absolute MCP directory> (--project NAME | --create NAME [--apply] | --board NAME [--apply] | --evidence NAME)')
  process.exit(2)
}

const home = resolve(directory)
const repo = fileURLToPath(new URL('../../', import.meta.url))
const python = join(home, '.venv', 'Scripts', 'python.exe')
const driver = 'applications/led_pf9.c'
const prefix = 'mcp__rtthread_studio__'
const sha = file => createHash('sha256').update(readFileSync(file)).digest('hex')
const ctx = new Context()
const services = []
let instance, step = 'load connector', toolCount = 0

function localPython(script, args) {
  return JSON.parse(execFileSync(python, ['-I', '-B', join(repo, script), ...args], {
    encoding: 'utf8', windowsHide: true, timeout: 30000, stdio: ['ignore', 'pipe', 'pipe']
  }))
}

async function connect() {
  // Only the service registry is needed, no user session or persistent store.
  for (const service of [SessionDataService, SessionProjectionRegistry, SystemPrompt,
                         ToolsService, nativeRegistry, McpClientHost]) {
    const layer = ctx.plugin(service, {})
    services.push(layer)
    await layer.await()
  }
  step = 'validate local configuration'
  const raw = localPython('MCP/client_config.py', ['deepseek', '--home', home])
  const config = ctx.mcpClientHost.validate(raw, ['rtthread_studio'])
  step = 'connect to the Studio MCP server'
  instance = ctx.mcpClientHost.mount(config)
  const handle = await instance.ready
  assert.equal(handle.current().state, 'connected')
  const tools = ctx.tools.getAll().filter(tool => handle.registers(tool))
  toolCount = tools.length
  assert(toolCount >= 39 && tools.every(tool => tool.name.startsWith(prefix)))
}

async function call(name, args = {}) {
  step = name
  const tool = ctx.tools.get(prefix + name)
  assert(tool)
  const value = await tool.execute(args, { signal: AbortSignal.timeout(310000) })
  assert.equal(value.content.length, 1)
  assert.equal(value.content[0].type, 'text')
  const data = JSON.parse(value.content[0].text)
  assert.deepEqual(data, JSON.parse(JSON.stringify(value.structuredContent)))
  if (args.project || args.name) assert.equal(data.project, project)
  assert(data.ok !== false)
  return data
}

const read = (start, lines) => call('studio_read_source', { project, path: driver, start, lines })

async function inspect() {
  const first = await read(1, 37)
  assert.match(first.sha256, /^[a-f0-9]{64}$/)
  let last = first, pages = 1
  while (last.next_start !== null) {
    assert.equal(last.next_start, last.end + 1)
    assert(last.next_start <= first.line_count)
    const next = await read(last.next_start, 37)
    assert(next.start === last.end + 1 && next.end >= next.start && next.sha256 === first.sha256)
    last = next
    pages++
  }
  assert.equal(last.end, first.line_count)
  const proof = await call('studio_results', { project })
  assert(proof.current_build && proof.all_passed)
  assert.match(proof.elf_sha256, /^[a-f0-9]{64}$/)
  const { queue, led } = proof.tests
  assert(queue.current_and_passed && led.current_and_passed)
  assert(queue.checks_passed === 13 && led.checks_passed === 16)
  return { pages, lines: first.line_count, driver_sha256: first.sha256,
           elf_sha256: proof.elf_sha256, checks: queue.checks_passed + led.checks_passed }
}

async function create(stock) {
  step = 'verify fresh project name and destination'
  const root = resolve(home, '..', 'Projects')
  const target = join(root, project)
  assert.equal(resolve(stock.projects_root), root)
  assert(!existsSync(target) && !stock.projects.some(row => row.name.toLowerCase() === project.toLowerCase()))
  const source = join(repo, 'examples', 'morse-beacon', 'led_pf9.c')
  assert.equal(sha(source), '4de203e9c6c1cb4a5466d2a970714313b7fce5a97519817d802bcb743ea530bf')
  // N is dash-dot with a seven-unit word gap. Keep the template's control ABI.
  const text = readFileSync(source, 'utf8').replaceAll('\r\n', '\n')
    .replace('K (-.-)', 'N (-.)').replace('fresh K', 'fresh N')
    .replaceAll('k_units', 'n_units').replace('3u, 1u, 1u, 1u, 3u, 7u', '3u, 1u, 1u, 7u')
  assert(text.includes('n_units[] = {3u, 1u, 1u, 7u}'))
  const plan = await call('studio_create_project', { name: project, apply: false })
  assert(plan.simulation_only && !plan.applied && plan.path === target && !existsSync(target))
  if (flag !== '--apply') return { mode: 'preview', path: target, applied: false }

  const made = await call('studio_create_project', { name: project, apply: true })
  assert(made.simulation_only && made.applied && made.path === target)
  const old = await read(1, 300)
  assert.equal(old.next_start, null)
  assert.equal(old.sha256, 'c603a85c22f4380caf66faf8c9cfcf99a96fa74c3a4f758121c9fd93ad5e8a12')
  const change = { project, path: driver, expected_sha256: old.sha256, old_text: old.text, new_text: text }
  const preview = await call('studio_edit_source', { ...change, apply: false })
  assert(!preview.applied && preview.before === old.sha256 && preview.diff && !preview.diff_truncated)
  const saved = await call('studio_edit_source', { ...change, apply: true })
  const current = await read(1, 300)
  assert(saved.applied && saved.sha256 === preview.sha256 && current.sha256 === saved.sha256)
  assert(current.text === text && current.sha256 === sha(join(target, driver)))

  const build = await call('studio_verify', { project, rebuild: true, report: false })
  assert(build.stage === 'complete' && build.same_binary && build.build_audit.clean)
  assert(build.total === 29 && build.passed === 29)
  assert(build.build.summary.errors === 0 && build.build.summary.warnings === 0)
  const proof = await inspect()
  const elf = sha(join(target, 'Debug', 'rtthread.elf'))
  assert(elf === build.elf_sha256 && elf === proof.elf_sha256 && proof.driver_sha256 === current.sha256)
  const capture = await call('studio_trace', { project, duration_ms: 11980, interval_ms: 50 })
  const report = await call('studio_report', { project, capture: false })
  assert(capture.elf_sha256 === elf && report.elf_sha256 === elf && !report.fresh_trace)
  const trace = join(home, 'logs', 'projects', project, 'scope.json')
  const csv = realpathSync(report.csv)
  const html = realpathSync(report.html)
  const exports = realpathSync(join(home, 'exports', 'reports', project))
  assert(dirname(dirname(csv)) === exports && dirname(csv) === dirname(html))
  assert.deepEqual(JSON.parse(readFileSync(trace, 'utf8')), capture)
  assert(capture.csv_sha256 === sha(csv) && report.sha256['scope.csv'] === capture.csv_sha256)
  assert(report.sha256['report.html'] === sha(html))
  step = 'Morse N timing'
  const timing = localPython('skills/rt-thread-studio/scripts/verify_trace.py', [
    '--trace', trace, '--csv', csv, '--project', project, '--elf-sha256', elf,
    '--pattern', '600,200,200,1400', '--slack-ticks', '0', '--min-cycles', '2'
  ])
  assert(timing.ok && timing.target_period_ticks === 2400)
  return { mode: 'built', ...proof, errors: 0, warnings: 0, samples: timing.samples,
           edges: timing.edge_count, complete_cycles: timing.complete_cycles, target_period_ticks: 2400,
           csv_sha256: capture.csv_sha256 }
}

// Local build only. Neither step downloads SDKs or opens a probe, a port or a GUI.
async function boardEvidence() {
  const report = await call('studio_evidence', { project })
  assert(report.target === 'hardware_project' && report.physical_run_verified === false)
  assert(report.reference_consistent && report.link_audit.clean && report.link_audit.map_verified)
  assert.equal(report.studio_nano_flag, false)
  assert.match(report.elf_sha256, /^[a-f0-9]{64}$/)
  return { mode: 'board-evidence', chip: report.profile.chip, elf_sha256: report.elf_sha256,
           files: report.reference_kernel.matched, versions: report.build_versions, build: report.build_summary,
           flash_bytes: report.memory.flash_bytes, ram_bytes: report.memory.ram_bytes,
           physical_run_verified: false }
}

async function boardDemo(stock) {
  const root = resolve(home, '..', 'Projects')
  const target = join(root, project)
  assert.equal(resolve(stock.projects_root), root)
  assert(!existsSync(target) && !stock.projects.some(row => row.name.toLowerCase() === project.toLowerCase()))
  const opts = { chip: 'STM32F103C8T6', board: 'custom-f103c8', with_sdk: false, offline: true }
  const env = await call('studio_environment', opts)
  assert(!env.applied && env.board_profile && env.chip_id === 'STM32F103C8')
  const args = { ...opts, name: project, settings: { clock_hz: 64000000 } }
  const plan = await call('studio_bringup', args)
  assert(!plan.applied && !plan.hardware_accessed && !existsSync(target))
  assert.equal(plan.environment.plan_sha256, env.plan_sha256)
  assert.equal(plan.board_plan.clock.sysclk_hz, args.settings.clock_hz)
  assert.deepEqual(plan.board_plan.pins, {})
  const ready = plan.can_apply && env.ready && env.changes.length === 0
  if (flag !== '--apply') return { mode: 'board-preview', applied: false, chip: opts.chip,
    ready, missing: env.changes, blocked: env.blocked, warnings: plan.board_plan.warnings }
  step = 'the compiler must already be available'
  assert(ready)
  const result = await call('studio_bringup', { ...args, apply: true, expected_sha256: plan.plan_sha256 })
  assert(result.applied && result.stage === 'complete' && !result.hardware_accessed && !result.flashed)
  const proof = await boardEvidence()
  assert(proof.chip === opts.chip && proof.elf_sha256 === result.evidence.elf_sha256)
  assert(proof.build.errors === 0 && proof.build.warnings === 0 && !proof.build.reused_elf)
  return { ...proof, mode: 'board-built' }
}

async function run() {
  try {
    await connect()
    const stock = await call('studio_projects')
    if (action === '--create') return await create(stock)
    if (action === '--board') return await boardDemo(stock)
    if (action === '--evidence') return await boardEvidence()
    assert(stock.projects.filter(row => row.name === project).length === 1)
    return { mode: 'read', ...await inspect() }
  } finally {
    try {
      if (instance) assert.equal((await instance.dispose())?.closeConfirmed, true)
    } finally {
      for (const layer of services.reverse()) await layer.dispose()
    }
  }
}

try {
  const data = await run()
  console.log(JSON.stringify({ ok: true, tools: toolCount, project, ...data }))
} catch {
  // A partial create may have left valuable files. Never delete or overwrite them.
  console.error(JSON.stringify({ ok: false, step, project, inspectBeforeRetry: flag === '--apply' }))
  process.exitCode = 1
}
