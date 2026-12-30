/**
 * claude-scrub for pi: redacts secrets in every tool result (failed ones too) before the model sees it, and
 * blocks a write or edit that would put a [REDACTED:…] marker or mask (a stored transcript shows masks padded
 * with `-`) into a file. The work is done by `claude-scrub hook`, the same command Claude Code's hooks run, fed
 * Claude-shaped events.
 *
 * It fails open: if the scrubber is missing, slow or answers garbage, the result passes through unchanged and no
 * tool is blocked (pi blocks a tool whose tool_call handler throws, so nothing here throws). Only a deliberate
 * deny from the scrubber blocks an edit.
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

export default function (pi) {
  pi.on("tool_result", async (event, ctx) => {
    try {
      const view = { content: event.content, details: event.details }
      if (event.structuredContent !== undefined) view.structuredContent = event.structuredContent
      const answer = await scrub({
        hook_event_name: "PostToolUse",
        tool_name: event.toolName,
        tool_input: event.input,
        tool_response: view,
        cwd: ctx?.cwd,
      })
      const red = answer?.hookSpecificOutput?.updatedToolOutput
      if (!red || !Array.isArray(red.content)) return undefined
      // Return content and structuredContent together: pi drops structuredContent when only content changes.
      const result = { content: red.content }
      if (red.details !== undefined) result.details = red.details
      if (event.structuredContent !== undefined && red.structuredContent !== undefined) {
        result.structuredContent = red.structuredContent
      }
      return result
    } catch {
      return undefined
    }
  })

  pi.on("tool_call", async (event, ctx) => {
    try {
      if (!EDIT_TOOLS.has(String(event.toolName).toLowerCase())) return undefined
      const answer = await scrub({ hook_event_name: "PreToolUse", tool_name: event.toolName, tool_input: event.input, cwd: ctx?.cwd })
      const out = answer?.hookSpecificOutput
      if (out?.permissionDecision === "deny") {
        return { block: true, reason: out.permissionDecisionReason || "claude-scrub refused this edit" }
      }
    } catch {}
    return undefined
  })
}
