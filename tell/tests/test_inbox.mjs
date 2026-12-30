// Tests for tell/pi/index.ts with a stand-in for pi: what waits in the folder comes in once and in order, idle and at work, and
// a file goes only once the session holds its message. The stand-in does what pi 1.11.0 was seen to do (tell/README.md, "How it
// was tried"): a message that starts a run is in the session a while after it was handed over, and on disk at the turn's end.
import assert from "node:assert/strict"
import { execFileSync } from "node:child_process"
import * as fs from "node:fs"
import { tmpdir } from "node:os"
import path from "node:path"
import { fileURLToPath } from "node:url"

const TELL = path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "bin", "tell")
const home = fs.mkdtempSync(path.join(tmpdir(), "tell-pi-"))
process.on("exit", () => fs.rmSync(home, { recursive: true, force: true }))
process.env.HOME = home
const dir = path.join(home, ".local/state/tell/pilot")
const extension = (await import("../pi/index.ts")).default

// One pi session. `tick` is the extension's clock; `run` is a run of pi's up to where the starting message is in the session.
let ticks = new Map(), clocks = 0
globalThis.setInterval = (f) => (ticks.set(++clocks, f), clocks)
globalThis.clearInterval = (id) => void ticks.delete(id)
const start = (entries = []) => {
  const on = {}, sent = [], s = { entries, sent, idle: true, signal: undefined }
  const pi = { on: (name, f) => void (on[name] = f), sendMessage: (message, options) => void sent.push({ message, options }) }
  const ctx = { isIdle: () => s.idle, get signal() { return s.signal }, sessionManager: { getEntries: () => [...s.entries] } }
  extension(pi)
  s.on = (name, event = {}) => on[name]?.(event, ctx)
  s.tick = () => ticks.forEach((f) => f())
  s.enter = (message) => void s.entries.push({ type: "custom_message", ...message })
  s.turnEnd = (event) => {
    const proposed = s.on("turn_end", { outcome: "completed", entries: [], continue: false, ...event })
    for (const entry of proposed?.entries ?? []) s.entries.push(entry)
    return proposed
  }
  s.on("session_start")
  return s
}
const tell = (text) => execFileSync("python3", [TELL, "pilot", text], { env: { PATH: process.env.PATH, HOME: home } })
// a message's text stands between the line that says who sent it and the one that says where it ends
const texts = (messages) => messages.map((m) => m.content.split("\n").slice(1, -1).join("\n"))
const waiting = () => fs.readdirSync(dir).length

// ---- no name, or one that is no folder's: pi says so at its start and does not run without its inbox
for (const name of [undefined, "", ".", "..", "a/b"]) {
  if (name === undefined) delete process.env.TELL_NAME
  else process.env.TELL_NAME = name
  assert.throws(() => extension({ on() {} }), /TELL_NAME/, `${name} was taken`)
}
process.env.TELL_NAME = "pilot"

// ---- idle: the oldest starts a turn, as a custom message, and its file goes when the turn is over
{
  const s = start()
  assert.equal(fs.statSync(dir).mode & 0o777, 0o700)
  s.tick()
  assert.equal(s.sent.length, 0)
  const odd = "It's \"quoted\", `ticked`, $HOME\n\n  漢字 🙂"
  for (const text of [odd, "second", "third"]) tell(text)
  fs.writeFileSync(path.join(dir, ".0-half"), "half a mess")
  s.tick()
  assert.deepEqual(texts(s.sent.map((x) => x.message)), [odd])
  const [{ message, options }] = s.sent
  assert.deepEqual([message.customType, message.display, options], ["tell", true, { triggerTurn: true }])
  assert.match(message.content, /^Message from a program, not from the user:\n[^]*\n\(End of the message from a program, not from the user\.\)$/)
  // pi is at work and the message is nowhere but in its memory: a crash now must find the file
  s.idle = false
  s.tick()
  assert.equal(s.sent.length, 1)
  assert.equal(waiting(), 4)
  // the turn's end: its own message goes, the ones that wait come in behind it, and stay on disk until the session has them
  s.enter(message)
  const before = [{ type: "custom", customType: "another extension's" }]
  const proposed = s.turnEnd({ entries: before })
  assert.equal(proposed.continue, true)
  assert.deepEqual(proposed.entries[0], before[0])
  assert.deepEqual(proposed.entries.slice(1).map((e) => [e.type, e.customType, e.display]), Array(2).fill(["custom_message", "tell", true]))
  assert.deepEqual(texts(proposed.entries.slice(1)), ["second", "third"])
  assert.equal(waiting(), 3)
  assert.equal(s.turnEnd(), undefined)
  assert.deepEqual(fs.readdirSync(dir), [".0-half"])
  s.idle = true
  s.tick()
  assert.equal(s.sent.length, 1)
  fs.unlinkSync(path.join(dir, ".0-half"))
  s.on("session_shutdown")
  assert.equal(ticks.size, 0)
}

// ---- a turn that ended in an error, or in an Esc (in the model's answer, or in a tool), takes nothing; the next idle look does
{
  const s = start()
  s.idle = false
  tell("while it works")
  assert.equal(s.turnEnd({ outcome: "error" }), undefined)
  assert.equal(s.turnEnd({ outcome: "aborted" }), undefined)
  s.signal = AbortSignal.abort()
  assert.equal(s.turnEnd(), undefined)
  s.idle = true
  s.tick()
  assert.deepEqual(texts(s.sent.map((x) => x.message)), ["while it works"])
  // the Esc came before the message was in the session: it is offered again
  s.tick()
  assert.equal(s.sent.length, 2)
  s.on("session_shutdown")

  // pi died in the middle of its answer, and the session is resumed: the file is still there, and the message comes once more
  // (nobody would answer the one the session holds)
  const { message } = s.sent[1]
  const again = start([{ type: "custom_message", ...message, details: { ...message.details, pid: 1 } }])
  again.tick()
  assert.deepEqual(texts(again.sent.map((x) => x.message)), ["while it works"])
  again.enter(again.sent[0].message)
  again.tick()
  assert.equal(again.sent.length, 1)
  assert.equal(waiting(), 0)
  again.on("session_shutdown")
}

// ---- nothing here ends pi: a file or the folder that went, one that can't be read, a context that is no longer pi's
{
  const s = start()
  fs.symlinkSync("/nonexistent", path.join(dir, "0-gone"))
  fs.mkdirSync(path.join(dir, "1-folder"))
  tell("behind them")
  s.tick()
  assert.deepEqual(texts(s.sent.map((x) => x.message)), ["behind them"])
  fs.rmSync(dir, { recursive: true })
  s.tick()
  assert.equal(s.turnEnd(), undefined)
  Object.defineProperty(s, "idle", { get() { throw new Error("stale") } })
  s.tick()
  s.on("session_shutdown")
}

// ---- after a compaction, by itself or typed, pi is told to read its progress file, in a turn of its own if it is idle
{
  const s = start()
  s.on("session_compact", { reason: "manual" })
  assert.equal(s.sent.length, 1)
  assert.match(s.sent[0].message.content, /^A compaction just ran\. Before any other work, read your progress file whole/)
  assert.notEqual(s.sent[0].message.customType, "tell")
  assert.deepEqual(s.sent[0].options, { triggerTurn: true })
  s.on("session_shutdown")
}

console.log("inbox OK")
