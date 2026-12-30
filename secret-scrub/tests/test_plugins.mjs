// Tests for the opencode and pi plugins with fake events; every secret here is randomly generated.
import assert from "node:assert/strict"
import { writeFileSync, mkdtempSync, mkdirSync, copyFileSync, symlinkSync, rmSync, chmodSync } from "node:fs"
import { homedir, tmpdir } from "node:os"
import path from "node:path"
import { fileURLToPath, pathToFileURL } from "node:url"

const here = path.dirname(fileURLToPath(import.meta.url))
const chars = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
const rand = (n) => Array.from({ length: n }, () => chars[Math.floor(Math.random() * chars.length)]).join("")
const tok = "ghp_" + rand(36)
const marker = "[REDACTED:github-token]"
const dataUrl = "data:image/png;base64," + rand(400) + "AIza" + rand(35)
let n = 0
// A fresh copy of a plugin module, reading CLAUDE_SCRUB_BIN as it is now.
const load = (rel, bin) => {
  process.env.CLAUDE_SCRUB_BIN = bin
  return import(new URL(`../${rel}?${n++}`, import.meta.url))
}
const tmp = mkdtempSync(path.join(tmpdir(), "claude-scrub-plugins-"))
process.on("exit", () => rmSync(tmp, { recursive: true, force: true })) // a failed run leaves nothing behind either
// The tool through isolated.py: no real key folder or config is read.
const scrubber = path.join(tmp, "scrubber.sh")
const quoted = (s) => `'${s.replaceAll("'", `'\\''`)}'` // for sh: a folder's name may hold a blank
writeFileSync(scrubber, `#!/bin/sh\nexec python3 -I ${quoted(path.join(here, "isolated.py"))} ${quoted(path.join(here, "..", "bin", "claude_scrub.py"))} "$@"\n`)
chmodSync(scrubber, 0o755)
const hang = path.join(tmp, "hang.sh")
writeFileSync(hang, "#!/bin/sh\nsleep 30 & wait\n")
chmodSync(hang, 0o755)

// ---- opencode
{
  const oc = await load("opencode/index.js", scrubber)
  const hooks = {}
  await oc.default.setup({ tool: { hook: async (name, cb) => void (hooks[name] = cb) } })

  class Thing {}
  const thing = new Thing()
  let ev = {
    tool: "bash", input: { command: "x" }, status: "completed",
    result: { content: `out ${tok}`, output: { stdout: `GITHUB_TOKEN=${tok}` }, metadata: { thing, n: 3, img: dataUrl } },
  }
  await hooks["execute.after"](ev)
  assert.ok(!JSON.stringify(ev.result).includes(tok), "opencode result not redacted")
  assert.equal(ev.result.metadata.thing, thing, "a non-JSON value was not kept")
  assert.equal(ev.result.metadata.n, 3)
  assert.equal(ev.result.metadata.img, dataUrl, "image data touched")

  class ToolError {
    constructor(p) { Object.assign(this, p) }
  }
  ev = { tool: "read", input: {}, status: "error", error: new ToolError({ message: `File not found: /tmp/${tok}`, metadata: { path: `/tmp/${tok}` } }) }
  await hooks["execute.after"](ev)
  assert.ok(ev.error instanceof ToolError, "error not rebuilt from its own class")
  assert.ok(!ev.error.message.includes(tok) && !ev.error.metadata.path.includes(tok), "opencode error not redacted")

  const clean = { content: "nothing secret" }
  ev = { tool: "bash", input: {}, status: "completed", result: clean }
  await hooks["execute.after"](ev)
  assert.equal(ev.result, clean, "a clean result was replaced")

  const typed = { content: `User has answered your questions: "Which key?"="${tok}"`, output: { answers: [[tok]] } }
  ev = { tool: "question", input: {}, status: "completed", result: typed }
  await hooks["execute.after"](ev)
  assert.equal(ev.result, typed, "what a person typed as an answer was redacted")

  await assert.rejects(hooks["execute.before"]({ tool: "edit", input: { filePath: "/tmp/x", oldString: "a", newString: marker } }), /marker/)
  await hooks["execute.before"]({ tool: "edit", input: { filePath: "/tmp/x", oldString: marker, newString: "b" } })
  await hooks["execute.before"]({ tool: "bash", input: { command: `echo ${marker}` } })


  // A result over 64 KiB of multi-byte text comes back whole (no character split between chunks).
  const jp = "これは試験用の長い文です。".repeat(4000)
  ev = { tool: "read", input: {}, status: "completed", result: { content: `GITHUB_TOKEN=${tok}\n` + jp } }
  await hooks["execute.after"](ev)
  assert.equal(ev.result.content, "GITHUB_TOKEN=[REDACTED:github-token]\n" + jp, "opencode: multi-byte text damaged")

  // A failed tool's cause chain is redacted at every level, each level keeping its class (opencode shows
  // the model the cause's message; its Plan plugin checks p.error.error instanceof ...).
  class Cause extends Error {}
  const cause = new Cause(`request failed: Authorization: Bearer ${tok}`)
  cause.cause = new Error(`inner ${tok}`)
  ev = { tool: "mcp_fetch", input: {}, status: "error", error: new ToolError({ message: cause.message, error: cause }) }
  await hooks["execute.after"](ev)
  assert.ok(ev.error instanceof ToolError && ev.error.error instanceof Cause && ev.error.error.cause instanceof Error)
  for (const e of [ev.error, ev.error.error, ev.error.error.cause]) {
    assert.ok(!String(e.message).includes(tok) && !String(e.stack ?? "").includes(tok), "a cause kept the token")
  }

  let RealToolError
  try {
    const real = path.join(homedir(), ".config/opencode/node_modules/@opencode/schema/dist/tool.js")
    RealToolError = (await import(pathToFileURL(real))).Tool.Error
  } catch {}
  if (RealToolError) { // opencode's own class, which the stand-in above cannot stand for
    const real = new Error(`fetch failed: Bearer ${tok}`)
    ev = { tool: "read", input: {}, status: "error", error: new RealToolError({ message: real.message, error: real }) }
    await hooks["execute.after"](ev)
    assert.ok(ev.error instanceof RealToolError && ev.error._tag === "Tool.Error" && ev.error.error instanceof Error)
    assert.ok(!ev.error.message.includes(tok) && !ev.error.error.message.includes(tok), "Tool.Error chain not redacted")
  } else console.log("NOT CHECKED: opencode is not installed for this account, so its own error class was not tried")

  // A relative edit path is the session's: inside claude-scrub's own folder, markers may be written.
  const repo = path.join(here, "..")
  const inRepo = {}
  await (await load("opencode/index.js", scrubber)).default.setup({ location: { directory: repo }, tool: { hook: async (name, cb) => void (inRepo[name] = cb) } })
  await inRepo["execute.before"]({ tool: "edit", input: { filePath: "tests/x.txt", oldString: "a", newString: marker } })
  const elsewhere = {}
  await (await load("opencode/index.js", scrubber)).default.setup({ location: { directory: "/tmp" }, tool: { hook: async (name, cb) => void (elsewhere[name] = cb) } })
  await assert.rejects(elsewhere["execute.before"]({ tool: "edit", input: { filePath: "tests/x.txt", oldString: "a", newString: marker } }), /marker/)

  // Fails open: a missing scrubber changes nothing and blocks nothing; a hung one is cut off by the timeout.
  const broken = await load("opencode/index.js", "/nonexistent/claude-scrub")
  const bh = {}
  await broken.default.setup({ tool: { hook: async (name, cb) => void (bh[name] = cb) } })
  const raw = { content: `out ${tok}` }
  ev = { tool: "bash", input: {}, status: "completed", result: raw }
  await bh["execute.after"](ev)
  assert.equal(ev.result, raw)
  await bh["execute.before"]({ tool: "write", input: { filePath: "/tmp/x", content: marker } })
  const t0 = Date.now()
  assert.equal(await oc.scrub({ hook_event_name: "PostToolUse" }, 300).then(() => null), null)
  const slow = await load("opencode/index.js", hang)
  assert.equal(await slow.scrub({ hook_event_name: "PostToolUse", tool_response: { x: tok } }, 300), null)
  assert.ok(Date.now() - t0 < 5000, "timeout did not cut the scrubber off")
}

// ---- pi
{
  const piMod = await load("pi/index.js", scrubber)
  const on = {}
  piMod.default({ on: (name, fn) => void (on[name] = fn) })

  let r = await on.tool_result({
    toolName: "bash", input: { command: "x" }, isError: true,
    content: [{ type: "text", text: `x ${tok}` }, { type: "image", data: dataUrl.slice(22), mimeType: "image/png" }],
    details: { stdout: tok, exitCode: 1 },
  })
  assert.ok(r && !JSON.stringify(r.content).includes(tok), "pi content not redacted (error result)")
  assert.equal(r.content[1].data, dataUrl.slice(22), "pi image data touched")
  assert.ok(!JSON.stringify(r.details).includes(tok) && r.details.exitCode === 1, "pi details not redacted or lost")

  r = await on.tool_result({ toolName: "mcp", input: {}, isError: false, content: [{ type: "text", text: tok }], structuredContent: { k: tok } })
  assert.ok(r.structuredContent && !JSON.stringify(r.structuredContent).includes(tok), "structuredContent not returned redacted")

  assert.equal(await on.tool_result({ toolName: "bash", input: {}, isError: false, content: [{ type: "text", text: "clean" }] }), undefined)

  assert.equal((await on.tool_call({ toolName: "write", input: { path: "/tmp/x", content: marker } }))?.block, true)
  assert.equal(await on.tool_call({ toolName: "edit", input: { path: "/tmp/x", edits: [{ oldText: marker, newText: "b" }] } }), undefined)
  assert.equal(await on.tool_call({ toolName: "bash", input: { command: `echo ${marker}` } }), undefined)


  const jp = "これは試験用の長い文です。".repeat(4000)
  r = await on.tool_result({ toolName: "read", input: {}, isError: false, content: [{ type: "text", text: `GITHUB_TOKEN=${tok}\n` + jp }] })
  assert.equal(r.content[0].text, "GITHUB_TOKEN=[REDACTED:github-token]\n" + jp, "pi: multi-byte text damaged")

  const repo = path.join(here, "..")
  assert.equal(await on.tool_call({ toolName: "write", input: { path: "tests/x.txt", content: marker } }, { cwd: repo }), undefined)
  assert.equal((await on.tool_call({ toolName: "write", input: { path: "tests/x.txt", content: marker } }, { cwd: "/tmp" }))?.block, true)

  const broken = await load("pi/index.js", "/nonexistent/claude-scrub")
  const bon = {}
  broken.default({ on: (name, fn) => void (bon[name] = fn) })
  assert.equal(await bon.tool_result({ toolName: "bash", input: {}, isError: false, content: [{ type: "text", text: tok }] }), undefined)
  assert.equal(await bon.tool_call({ toolName: "write", input: { path: "/tmp/x", content: marker } }), undefined)
}

// ---- the program beside the plugin: with no CLAUDE_SCRUB_BIN each finds ../bin/claude-scrub from its own file, and from a link
// to it, in a folder whose name a URL writes another way
{
  delete process.env.CLAUDE_SCRUB_BIN
  // a claude-scrub on the PATH that answers nothing: the one beside has to win over it
  const before = process.env.PATH
  mkdirSync(path.join(tmp, "deaf"))
  writeFileSync(path.join(tmp, "deaf", "claude-scrub"), "#!/bin/sh\n", { mode: 0o755 })
  process.env.PATH = `${path.join(tmp, "deaf")}:${before}`
  const kit = path.join(tmp, "a kit #1%20")
  for (const dir of ["bin", "pi", "opencode", "links"]) mkdirSync(path.join(kit, dir), { recursive: true })
  copyFileSync(scrubber, path.join(kit, "bin", "claude-scrub"))
  chmodSync(path.join(kit, "bin", "claude-scrub"), 0o755)
  for (const name of ["pi", "opencode"]) {
    copyFileSync(path.join(here, "..", name, "index.js"), path.join(kit, name, "index.mjs"))
    symlinkSync(path.join(kit, name, "index.mjs"), path.join(kit, "links", `${name}.mjs`))
    for (const file of [path.join(kit, name, "index.mjs"), path.join(kit, "links", `${name}.mjs`)]) {
      const { scrub } = await import(`${pathToFileURL(file)}?${n++}`)
      const answer = await scrub({ hook_event_name: "PostToolUse", tool_name: "bash", tool_response: { x: tok } })
      assert.equal(answer?.hookSpecificOutput?.updatedToolOutput?.x, marker, `${file} did not find the program beside it`)
    }
  }
  // A copy of the file with no program beside it takes `claude-scrub` from the PATH.
  const alone = path.join(tmp, "alone")
  for (const dir of ["plugin", "path"]) mkdirSync(path.join(alone, dir), { recursive: true })
  copyFileSync(scrubber, path.join(alone, "path", "claude-scrub"))
  chmodSync(path.join(alone, "path", "claude-scrub"), 0o755)
  process.env.PATH = `${path.join(alone, "path")}:${before}`
  for (const name of ["pi", "opencode"]) {
    const file = path.join(alone, "plugin", `${name}.mjs`)
    copyFileSync(path.join(here, "..", name, "index.js"), file)
    const { scrub } = await import(pathToFileURL(file))
    const answer = await scrub({ hook_event_name: "PostToolUse", tool_name: "bash", tool_response: { x: tok } })
    assert.equal(answer?.hookSpecificOutput?.updatedToolOutput?.x, marker, `${name}: a copy alone did not take the PATH's program`)
  }
  process.env.PATH = before
}

console.log("plugins OK")
