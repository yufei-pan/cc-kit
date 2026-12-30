/**
 * claude-scrub for OpenCode v2: redacts secrets in every tool result before the model sees it, and refuses an
 * edit that would write a [REDACTED:…] marker or mask (a stored transcript shows masks padded with `-`) into a
 * file. The work is done by `claude-scrub hook`, the same command Claude Code's hooks run, fed Claude-shaped events.
 *
 * It fails open: if the scrubber is missing, slow or answers garbage, the result passes through unchanged and no
 * tool is blocked. Only a deliberate deny from the scrubber blocks an edit.
 */
import { spawn } from "node:child_process"
import { existsSync, realpathSync } from "node:fs"
import { dirname, join } from "node:path"
import { fileURLToPath } from "node:url"

// The program in this plugin's own folder (../bin from this file, a link to it followed); a copy of this file put
// elsewhere has none beside it and takes `claude-scrub` from the PATH.
const BESIDE = join(dirname(realpathSync(fileURLToPath(import.meta.url))), "../bin/claude-scrub")
const BIN = process.env.CLAUDE_SCRUB_BIN || (existsSync(BESIDE) ? BESIDE : "claude-scrub")
// The scrubber's time grows with a result's size. What 30 s covers is in limitations.md (the entry on large
// tool results); past it the result passes unredacted: a slow scrubber must not hang the agent.
const TIMEOUT_MS = 30_000
const EDIT_TOOLS = new Set(["write", "edit", "multiedit", "patch", "apply_patch", "applypatch"])

/** The scrubber's answer to one hook event, or null on any failure. */
export function scrub(event, timeoutMs = TIMEOUT_MS) {
  return new Promise((resolve) => {
    let out = ""
    let done = false
    let child
    const finish = (value) => {
      if (done) return
      done = true
      clearTimeout(timer)
      resolve(value)
    }
    const timer = setTimeout(() => {
      try {
        child?.stdout?.destroy() // a grandchild still holding the pipe must not keep this process waiting
        child?.kill("SIGKILL")
      } catch {}
      finish(null)
    }, timeoutMs)
    try {
      const input = JSON.stringify(event, (_, v) => (typeof v === "bigint" ? String(v) : v))
      child = spawn(BIN, ["hook"], { stdio: ["pipe", "pipe", "ignore"] })
      child.on("error", () => finish(null))
      child.stdout.setEncoding("utf8") // a character split across two chunks stays whole
      child.stdout.on("data", (chunk) => (out += chunk))
      child.on("close", () => {
        try {
          finish(out.trim() ? JSON.parse(out) : null)
        } catch {
          finish(null)
        }
      })
      child.stdin.on("error", () => {})
      child.stdin.end(input)
    } catch {
      finish(null)
    }
  })
}

/**
 * original with each string replaced by its counterpart in redacted, everything else kept as it was (so values
 * JSON can't carry, such as class instances, survive). Unchanged parts are shared, not copied.
 */
export function mergeStrings(original, redacted) {
  if (typeof original === "string") return typeof redacted === "string" ? redacted : original
  if (Array.isArray(original)) {
    if (!Array.isArray(redacted)) return original
    let changed = false
    const out = original.map((v, i) => {
      const n = mergeStrings(v, redacted[i])
      if (n !== v) changed = true
      return n
    })
    return changed ? out : original
  }
  if (original && typeof original === "object" && Object.getPrototypeOf(original) === Object.prototype) {
    if (!redacted || typeof redacted !== "object") return original
    let changed = false
    const out = { ...original }
    for (const k of Object.keys(original)) {
      if (!(k in redacted)) continue
      const n = mergeStrings(original[k], redacted[k])
      if (n !== original[k]) {
        out[k] = n
        changed = true
      }
    }
    return changed ? out : original
  }
  return original
}

const redactedOutput = (answer) => answer?.hookSpecificOutput?.updatedToolOutput

/**
 * An error and its causes (Tool.Error's `error`, an Error's `cause`), outermost first. opencode shows the model a
 * cause's message when there is one, so every level is redacted.
 */
function causeChain(err) {
  const chain = []
  for (let e = err; e && typeof e === "object" && chain.length < 8 && !chain.includes(e); ) {
    chain.push(e)
    e = e.error !== undefined && typeof e.error === "object" ? e.error : e.cause
  }
  return chain
}

/** A copy of e with the same prototype and properties (frozen or not), some values replaced. */
function cloneWith(e, values) {
  const desc = Object.getOwnPropertyDescriptors(e)
  for (const [k, v] of Object.entries(values)) {
    // A replaced accessor (Node's Error.stack is one) becomes a plain value.
    desc[k] = { value: v, writable: true, configurable: desc[k]?.configurable ?? true, enumerable: desc[k]?.enumerable ?? false }
  }
  return Object.create(Object.getPrototypeOf(e), desc)
}

/** event.error with every message, stack and string cause along its chain redacted; each level keeps its class. */
export async function redactError(event, cwd) {
  const chain = causeChain(event.error)
  const view = chain.map((e) => ({
    message: typeof e.message === "string" ? e.message : undefined,
    stack: typeof e.stack === "string" ? e.stack : undefined,
    metadata: e.metadata,
    error: typeof e.error === "string" ? e.error : undefined,
  }))
  const red = redactedOutput(
    await scrub({ hook_event_name: "PostToolUse", tool_name: event.tool, tool_input: event.input, tool_response: { errors: view }, cwd }),
  )
  if (!red || !Array.isArray(red.errors)) return
  // Rebuild from the innermost cause out, so each level points at its redacted cause.
  let inner
  for (let i = chain.length - 1; i >= 0; i--) {
    const e = chain[i]
    const fields = mergeStrings(view[i], red.errors[i])
    const values = {}
    for (const k of ["message", "stack", "metadata", "error"]) {
      if (view[i][k] !== undefined && fields[k] !== view[i][k]) values[k] = fields[k]
    }
    if (inner !== chain[i + 1]) {
      if (e.error === chain[i + 1]) values.error = inner
      else values.cause = inner
    }
    inner = Object.keys(values).length ? cloneWith(e, values) : e
  }
  event.error = inner
}

export default {
  id: "claude-scrub",
  async setup(ctx) {
    const cwd = ctx.location?.directory // relative edit paths are the session's, not the server's
    // A tool's result or error, before the model sees it.
    await ctx.tool.hook("execute.after", async (event) => {
      try {
        if (event.status === "completed" && event.result && typeof event.result === "object") {
          const red = redactedOutput(
            await scrub({ hook_event_name: "PostToolUse", tool_name: event.tool, tool_input: event.input, tool_response: event.result, cwd }),
          )
          if (red) event.result = mergeStrings(event.result, red)
        } else if (event.status === "error" && event.error && typeof event.error === "object") {
          await redactError(event, cwd)
        }
      } catch {
        // fail open: the result stays as it was
      }
    })

    // Refuse an edit that would write a redaction marker over the real secret behind it.
    await ctx.tool.hook("execute.before", async (event) => {
      let answer = null
      try {
        if (EDIT_TOOLS.has(String(event.tool).toLowerCase())) {
          answer = await scrub({ hook_event_name: "PreToolUse", tool_name: event.tool, tool_input: event.input, cwd })
        }
      } catch {}
      const out = answer?.hookSpecificOutput
      if (out?.permissionDecision === "deny") throw new Error(out.permissionDecisionReason || "claude-scrub refused this edit")
    })
  },
}
