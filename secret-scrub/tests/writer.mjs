// The test suite's Node writer (test_race_strict in test_claude_scrub.py): it appends numbered JSONL records every
// CADENCE ms until STOP exists, then writes the count to DONE.
//   promises  fs.promises.appendFile per record: open, write, close as three thread-pool jobs (ms apart under load)
//   sync      appendFileSync per record (one open, write and close, as Claude Code and pi add a line to a session)
//   handle    one FileHandle opened 'a' for 20 records, then closed and opened again (as a background command's output is written)
//   big       as promises, but every 10th record is ~600 KiB, which Node writes in 512 KiB pieces, the fd held between
// Every 10th record holds a made-up token, as the suite's race does.
import { promises as fsp, appendFileSync, existsSync, writeFileSync } from "node:fs"
const [path, mode, cadence, stop, done] = process.argv.slice(2)
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const tok = (k) => "ghp_" + String(k).padStart(36, "7")
const rec = (k) => JSON.stringify({ n: k, text: k % 10 === 0 ? `GITHUB_TOKEN=${tok(k)}` : `line ${k}`,
  pad: mode === "big" && k % 10 === 5 ? "x".repeat(600 * 1024) : undefined }) + "\n"
let k = 0
let h = null
while (!existsSync(stop)) {
  if (mode === "sync") appendFileSync(path, rec(k))
  else if (mode === "handle") {
    if (!h) h = await fsp.open(path, "a")
    await h.appendFile(rec(k))
    if (k % 20 === 19) { await h.close(); h = null }
  } else await fsp.appendFile(path, rec(k))
  k++
  await sleep(Number(cadence))
}
if (h) await h.close()
writeFileSync(done, String(k))
