// The mod's wiring, against Claude Code's own dispatcher: which rows and attachments it hands to the program, what comes back,
// and that a program that fails lets the text on as it was. The program is a stand-in here; what it masks is
// tests/test_*.py's job.
// Run: claude plugin test secret-scrub
import { describe, expect, mock, test } from 'claude-code/testing'
import type { Engine } from 'claude-code/testing'
import type { On, SessionAppendInput } from 'claude-code'

type Row = Pick<SessionAppendInput, 'door' | 'origin' | 'message'>
type Block = SessionAppendInput['message']['content'][number]
const text = (t: string) => ({ type: 'text' as const, text: t })
const result = (content: string | ReturnType<typeof text>[], is_error?: boolean) =>
  ({ type: 'tool_result' as const, tool_use_id: 'toolu_1', content, is_error })
const user = (...content: Block[]) => ({ type: 'user' as const, role: 'user' as const, content })
const queued = (t: string) => ({ type: 'attachment' as const, name: 'queued_command', role: 'user' as const, content: [text(t)] })
const tool = (name: string) => ({ kind: 'tool' as const, tool: name })
const notice = { kind: 'task-notification' } as const
// how the result of a refused call starts, in the main conversation and in a subagent (seen on 2.1.354 and 2.1.355); what
// comes after it is made up
const NO = "The user doesn't want to proceed with this tool use. Made up: nothing was changed."
const SUB = 'Permission for this tool use was denied. The tool use was rejected. Made up: nothing was changed.'

const MASKED: Record<string, Row> = {
  'a failed Bash command': { door: 'tool-result', origin: tool('Bash'), message: user(result('Exit code 1\nKEY', true)) },
  'a failed command whose output quotes a refusal': { door: 'tool-result', origin: tool('Bash'), message: user(result(`Exit code 1\n${NO} KEY`, true)) },
  'a failed MCP call, its result in blocks': { door: 'tool-result', origin: tool('mcp__a__b'), message: user(result([text('no: KEY')], true)) },
  'a typed command\'s output': { door: 'command', origin: { kind: 'unclassified' }, message: user(text('<bash-stdout>KEY</bash-stdout><bash-stderr></bash-stderr>')) },
  'a Monitor line that starts a turn': { door: 'prompt', origin: notice, message: user(text('<task-notification>KEY</task-notification>')) },
  'a Monitor line in a running turn': { door: 'delivery', origin: notice, message: queued('KEY') },
  'why a Stop hook objected': { door: 'note', origin: { kind: 'engine' }, message: user(text('Stop hook feedback:\n[./check.sh]: KEY')) },
}
const LEFT: Record<string, Row> = {
  'a typed prompt': { door: 'prompt', origin: { kind: 'composer' }, message: user(text('use KEY')) },
  'a prompt from the phone': { door: 'prompt', origin: { kind: 'bridge' }, message: user(text('use KEY')) },
  'a prompt typed during a turn': { door: 'delivery', origin: { kind: 'composer' }, message: queued('use KEY') },
  'a typed command': { door: 'command', origin: { kind: 'unclassified' }, message: user(text('<bash-input>login KEY</bash-input>')) },
  'a result that worked, which the settings hook has masked': { door: 'tool-result', origin: tool('Bash'), message: user(result('KEY')) },
  'a refused call with a note': { door: 'tool-result', origin: tool('Bash'), message: user(result(`${NO} The note:\nuse KEY`, true)) },
  'a refused call with no note': { door: 'tool-result', origin: tool('Bash'), message: user(result(`${NO} No note.`, true)) },
  'a refused call, its result in blocks': { door: 'tool-result', origin: tool('Bash'), message: user(result([text(`${NO} The note:\nuse KEY`)], true)) },
  'a subagent\'s refused call with a note': { door: 'tool-result', origin: tool('Bash'), message: user(result(`${SUB} The note:\nuse KEY`, true)) },
  'a Monitor line\'s queue record, which the model never reads': { door: 'queue', origin: notice, message: user(text('KEY')) },
  'a note of Claude Code\'s own': { door: 'note', origin: { kind: 'engine' }, message: user(text('[Request interrupted by user] KEY')) },
  'the model\'s reply': { door: 'response', origin: { kind: 'model', model: 'm' }, message: { type: 'assistant', role: 'assistant', content: [text('KEY')] } },
}
const ATTACHED_MASKED = {
  'a file named with @': 'file', 'a file that changed on disk': 'edited_text_file', 'an MCP resource named with @': 'mcp_resource',
  'a selection in an IDE': 'selected_lines_in_ide', 'what a hook of the user\'s adds': 'hook_additional_context',
  'a hook\'s plain output': 'hook_success', 'why a hook refused or objected': 'hook_blocking_error',
  'what an async hook answers': 'async_hook_response',
}
const ATTACHED_LEFT = {
  'CLAUDE.md': 'instructions', 'a CLAUDE.md further down': 'nested_memory',
  'a prompt typed during a turn': 'queued_command', 'Claude Code\'s own note': 'date',
}

/** The program beneath the mod: `answer` gives its stdout from what it is handed, or throws, as a missing one does. */
function world(on: On, answer: (handed: string) => string) {
  const runs: { argv: readonly string[]; cwd: string | undefined }[] = []
  on('process.run', (_, e) => {
    runs.push({ argv: e.argv, cwd: e.init?.cwd })
    const event = JSON.parse(e.init?.stdin ?? '')
    expect(event.hook_event_name).toBe('PostToolUse')
    return { value: { exitCode: 0, stdout: answer(JSON.stringify(event.tool_response)), stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }
  })
  on('prompt.attachment', (_, e) => ({ text: e.text }))
  return { runs, stored: mock.session(on) }
}
const masks = (handed: string) =>
  JSON.stringify({ hookSpecificOutput: { hookEventName: 'PostToolUse', updatedToolOutput: JSON.parse(handed.replaceAll('KEY', 'MASK')) } })

async function append($: Engine, row: Row) {
  const { message } = await $.session.append({ ...row, uuid: 'u1' })
  return JSON.stringify(message?.content)
}
const attach = async ($: Engine, type: string) => (await $.prompt.attachment({ type, text: 'API_KEY=KEY', origin: { kind: 'engine' } })).text

function ranOnce(runs: ReturnType<typeof world>['runs']) {
  expect(runs.length).toBe(1)
  // from `/`: in a session whose own folder is gone nothing would start; and the program beside the mod, no other
  expect(runs[0]?.cwd).toBe('/')
  expect(runs[0]?.argv[0]).toMatch(/\/secret-scrub\/bin\/claude-scrub$/)
  expect(runs[0]?.argv.slice(1)).toEqual(['hook'])
}

describe('masked', () => {
  for (const [name, row] of Object.entries(MASKED)) {
    test(name, async ($, on) => {
      const w = world(on, masks)
      const got = await append($, row)
      expect(got).toBe(JSON.stringify(row.message.content).replaceAll('KEY', 'MASK'))
      expect(JSON.stringify(w.stored.appended().map(r => r.message.content))).toBe(`[${got}]`)
      ranOnce(w.runs)
    })
  }
  for (const [name, type] of Object.entries(ATTACHED_MASKED)) {
    test(name, async ($, on) => {
      const w = world(on, masks)
      expect(await attach($, type)).toBe('API_MASK=MASK')
      ranOnce(w.runs)
    })
  }
  test('a failed result, and not the note typed on allowing its call', async ($, on) => {
    const w = world(on, masks)
    const row: Row = { door: 'tool-result', origin: tool('Bash'), message: user(result('Exit code 1\nKEY', true), text('use KEY')) }
    expect(await append($, row)).toBe(JSON.stringify([result('Exit code 1\nMASK', true), text('use KEY')]))
    ranOnce(w.runs)
  })
})

describe('left as it is, the program not started', () => {
  for (const [name, row] of Object.entries(LEFT)) {
    test(name, async ($, on) => {
      const w = world(on, masks)
      expect(await append($, row)).toBe(JSON.stringify(row.message.content))
      expect(w.runs.length).toBe(0)
    })
  }
  for (const [name, type] of Object.entries(ATTACHED_LEFT)) {
    test(`attached: ${name}`, async ($, on) => {
      const w = world(on, masks)
      expect(await attach($, type)).toBe('API_KEY=KEY')
      expect(w.runs.length).toBe(0)
    })
  }
})

describe('the text goes on as it was when the program', () => {
  const answers: Record<string, () => string> = {
    'finds nothing': () => '',
    'does not start': () => { throw new Error('ENOENT') },
    'answers no JSON, or part of it': () => '{"hookSpecificOutput": {"updatedToolOutput": [',
    'answers another shape': () => '{}',
  }
  for (const [name, answer] of Object.entries(answers)) {
    test(name, async ($, on) => {
      const w = world(on, answer)
      const row = MASKED['a failed Bash command']!
      expect(await append($, row)).toBe(JSON.stringify(row.message.content))
      expect(w.runs.length).toBe(1)
      expect(w.stored.appended().length).toBe(1)
    })
    test(`${name}, for an attachment`, async ($, on) => {
      const w = world(on, answer)
      expect(await attach($, 'file')).toBe('API_KEY=KEY')
      expect(w.runs.length).toBe(1)
    })
  }
})
