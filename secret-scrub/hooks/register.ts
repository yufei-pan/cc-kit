// The mod: masks what reaches the model by a way the PostToolUse hook in hooks.json can't: a failed tool's result, a file or
// MCP resource named with @, a file changed on disk, a selection in an IDE, what the user's own hooks add,
// a Monitor's or background task's notice, the output of a command typed with `!`. Each goes through the same
// `claude-scrub hook` before it is stored and sent. What a person types, in a prompt or at a permission prompt, stays as
// typed: a key given on purpose has to arrive. What the hook has masked is not read twice, and the hook stays: a Claude
// Code that does not load this mod says so in its debug log alone.
import type { EngineInterface, Register, SessionAppendInput } from 'claude-code'

type Block = SessionAppendInput['message']['content'][number]

// How a refused call's result starts, in the main conversation and in a subagent: the person's note is in it
const REFUSED =
  /^(The user doesn't want to proceed with this tool use\.|Permission for this tool use was denied\. The tool use was rejected)/

// only a tool result carries is_error
const isFailure = (b: Block) =>
  b.is_error === true && !REFUSED.test(String(Array.isArray(b.content) ? b.content[0]?.text : b.content))

const isMissedByHook = ({ door, origin, message }: SessionAppendInput) =>
  door === 'tool-result' ? message.content.some(isFailure)
  : door === 'command' ? message.content.some(b => b.type === 'text' && String(b.text).startsWith('<bash-stdout>'))
  // why a Stop hook wants the turn to go on; Claude Code's own notes come by this door too
  : door === 'note' ? message.content.some(b => b.type === 'text' && String(b.text).startsWith('Stop hook feedback:'))
  : origin.kind === 'task-notification'

// The masked copy of `value`, or undefined with nothing to mask. From `/`: the session's folder, where a program would
// start, may be gone
async function masked<T>($: EngineInterface, value: T): Promise<T | undefined> {
  const stdin = JSON.stringify({ hook_event_name: 'PostToolUse', tool_response: value })
  const { stdout } = await $.process.run([`${$.plugin.root}/bin/claude-scrub`, 'hook'], { cwd: '/', stdin })
  return stdout ? JSON.parse(stdout).hookSpecificOutput.updatedToolOutput : undefined
}

export const register: Register = on => {
  // Each .catch lets the text on unmasked, as with the hook; with none, one hang of the worker unloads the mod
  on('session.append', { door: ['tool-result', 'command', 'prompt', 'delivery', 'note'] }, async ($, e, next) => {
    const clean = isMissedByHook(e) ? await masked($, e.message.content) : undefined
    if (!clean) return next(e)
    // a text beside a failed result is the person's note, typed on allowing the call: it stays
    const content = e.message.content.map((b, i) => (e.door === 'tool-result' && b.type === 'text' ? b : clean[i]!))
    return next({ ...e, message: { ...e.message, content } })
  }).catch(($, e, next) => next(e))

  // Files and resources are taken here: a session.append rewrite of a row with a picture is dropped. What other attachments
  // hold goes as it is, a CLAUDE.md too
  on('prompt.attachment', {
    type: ['file', 'edited_text_file', 'mcp_resource', 'selected_lines_in_ide', 'hook_additional_context', 'hook_success',
      'hook_blocking_error', 'async_hook_response'],
  }, async ($, e, next) => {
    const text = await masked($, e.text)
    return next(text === undefined ? e : { ...e, text })
  }).catch(($, e, next) => next(e))
}
