// The wiring, against the engine's own dispatcher and a mocked clock. This file: the transcript's newest main-thread assistant line, read back from
// its end (the path from the engine, then dd). The register tests are several files, one per subject; the world they share is fixtures/register-world.ts. Run: claude plugin test idle-compact
import { describe, expect, test } from 'claude-code/testing'
import type { Engine } from 'claude-code/testing'
import type { On } from 'claude-code'
import {
  MIN,
  T0,
  ID,
  KIT_RUN_WORDS,
  CONFIG,
  OTHER_SESSION,
  LONG,
  world,
  start,
  ASK_RECORD,
  tline,
  transcriptOf,
  record,
  recordIn,
  WOKEN,
  openAsk,
} from './fixtures/register-world'

describe("the transcript's newest main-thread assistant line, read from its end", () => {
  // Each case: an open record at the clock's start, a main-thread assistant line after it (a request answered it: settled, no wake-up) and an
  // older one before it (read instead, the record would be owed and woken). So a wrong read shows as a wake-up.
  const ANSWERED = tline(T0 + 5_000, { uuid: 'answered' })
  const filler = (bytes: number) => {
    const one = JSON.stringify({ type: 'progress', isSidechain: false, data: { text: 'ü→ '.repeat(30) } }) // multi-byte: dd's offsets are bytes
    return Array.from({ length: Math.ceil(bytes / (new TextEncoder().encode(one).length + 1)) }, () => one)
  }
  async function settledBy($: Engine, on: On, transcript: string) {
    const { w, clock, lines } = world(on, { files: new Map([[ASK_RECORD, openAsk(T0)]]), transcript })
    await start($)
    await clock.advance(1 * MIN)
    return { w, clock, lines }
  }

  test('the line is found in the last 64 KiB: one read', LONG, async ($, on) => {
    const transcript = transcriptOf(...filler(100_000), tline(T0 - MIN), ANSWERED, ...filler(30_000))
    const { w } = await settledBy($, on, transcript)
    const size = new TextEncoder().encode(transcript).length
    expect(w.ddReads).toEqual([{ skip: size - 64 * 1024, count: 64 * 1024 }])
    expect([recordIn(w)?.settled, w.calls.submit ?? 0]).toEqual([T0 + MIN, 0])
  })

  test('one 5 MiB back is found through 4 MiB reads', LONG, async ($, on) => {
    const transcript = transcriptOf(tline(T0 - MIN), ANSWERED, ...filler(5 * 1024 * 1024))
    const { w } = await settledBy($, on, transcript)
    const size = new TextEncoder().encode(transcript).length
    const first = size - 64 * 1024
    expect(w.ddReads).toEqual([
      { skip: first, count: 64 * 1024 },
      { skip: first - 4 * 1024 * 1024, count: 4 * 1024 * 1024 },
      { skip: 0, count: first - 4 * 1024 * 1024 },
    ])
    expect([recordIn(w)?.settled, w.calls.submit ?? 0]).toEqual([T0 + MIN, 0])
  })

  test('a line split across two reads is read whole: the first read starts inside it', LONG, async ($, on) => {
    const long = tline(T0 + 5_000, { uuid: 'answered', message: { role: 'assistant', content: [{ type: 'text', text: 'é'.repeat(20_000) }] } })
    const transcript = transcriptOf(tline(T0 - MIN), long, ...filler(40_000))
    const bytes = new TextEncoder().encode(transcript)
    const lineEnd = new TextEncoder().encode(transcriptOf(tline(T0 - MIN), long)).length
    expect(bytes.length - 64 * 1024).toBeLessThan(lineEnd - 1) // the cut falls inside the long line...
    expect(bytes.length - 64 * 1024).toBeGreaterThan(lineEnd - new TextEncoder().encode(long).length) // ...after its start
    const { w } = await settledBy($, on, transcript)
    expect(w.ddReads.length).toBe(2)
    expect([recordIn(w)?.settled, w.calls.submit ?? 0]).toEqual([T0 + MIN, 0])
  })

  test('a torn last line and a dozen bookkeeping lines after the line are passed over: the torn one is whole and would parse, and is after the record', LONG, async ($, on) => {
    const book = Array.from({ length: 12 }, (_, i) => JSON.stringify({ type: i % 2 ? 'queue-operation' : 'system', isSidechain: false, timestamp: new Date(T0 + 6_000 + i).toISOString() }))
    // No newline after it: still being written. Read, it would settle the record; passed over, the line before the record is
    // the newest, so the record is owed and woken.
    const transcript = transcriptOf(tline(T0 - MIN), ...book) + tline(T0 + 9_000)
    const { w } = await settledBy($, on, transcript)
    expect(w.submits.map(s => s.text)).toEqual([WOKEN])
  })

  test("a dd that hangs is ended at its 10 s, as the engine ends it (it throws): no decision, one error line, and the next tick reads again", LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { files: new Map([[ASK_RECORD, openAsk(T0)]]), transcript: transcriptOf(tline(T0 - MIN)), hang: new Set(['dd']) })
    await start($)
    await clock.advance(1 * MIN + 9_999)
    expect(lines().filter(l => l.outcome === 'error')).toEqual([])
    await clock.advance(1)
    expect(lines().filter(l => l.outcome === 'error')).toEqual([expect.objectContaining({ where: 'transcript', message: KIT_RUN_WORDS })])
    expect(w.calls.submit ?? 0).toBe(0)
    w.hang.delete('dd')
    await clock.advance(1 * MIN)
    expect(w.submits.map(s => s.text)).toEqual([WOKEN])
  })

  test('a failed read answers no decision and logs one error, whatever the ticks after', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { files: new Map([[ASK_RECORD, openAsk(T0)]]), transcript: transcriptOf(tline(T0 - MIN)), ddFails: true })
    await start($)
    await clock.advance(3 * MIN)
    expect([w.calls.submit ?? 0, recordIn(w)?.settled]).toEqual([0, undefined])
    expect(lines().filter(l => l.outcome === 'error')).toEqual([expect.objectContaining({ where: 'transcript', message: expect.stringContaining('dd exit 1') })])
    w.ddFails = false
    await clock.advance(1 * MIN)
    expect(w.submits.map(s => s.text)).toEqual([WOKEN]) // owed: the line before the record is the newest
  })

  test('no transcript at the path the engine names: no decision, one error line', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { files: new Map([[ASK_RECORD, openAsk(T0)]]), transcript: undefined })
    await start($)
    await clock.advance(2 * MIN)
    expect(w.calls.submit ?? 0).toBe(0)
    expect(lines().filter(l => l.outcome === 'error').map(l => l.where)).toEqual(['transcript'])
  })

  // A session that enters a git worktree takes its transcript to that folder's project.
  test('the transcript is read where the engine says it is at each look, wherever that lies', LONG, async ($, on) => {
    const { w, clock } = world(on, { files: new Map([[ASK_RECORD, openAsk(T0)]]), transcript: transcriptOf(tline(T0 - MIN)) })
    w.records.set('5151.json', record(5151, '777000')) // open in another process: the first check leaves the record open
    w.procs.set(5151, '777000')
    await start($)
    await clock.advance(1 * MIN)
    w.project = '/srv/another-disk/claude-projects/-work--claude-worktrees-wt'
    w.transcript = transcriptOf(tline(T0 - MIN), ANSWERED)
    await clock.advance(1 * MIN)
    expect(recordIn(w)?.settled).toBe(T0 + 2 * MIN)
    expect(w.ddFiles.slice(0, 2)).toEqual([`${CONFIG}/projects/-work/${ID}.jsonl`, `${w.project}/${ID}.jsonl`])
  })

  // The other conversation's reply is after the record: read, it would settle it.
  test("the engine naming another conversation's transcript: no decision, one error line, and the record stays open", LONG, async ($, on) => {
    const { w, clock, lines } = world(on, {
      files: new Map([[ASK_RECORD, openAsk(T0)]]),
      transcript: transcriptOf(tline(T0 - MIN)),
      namedTranscript: `${CONFIG}/projects/-work/${OTHER_SESSION}.jsonl`,
      otherTranscript: transcriptOf(tline(T0 + 5_000)),
    })
    await start($)
    await clock.advance(2 * MIN)
    expect([w.calls.submit ?? 0, w.ddReads, recordIn(w)?.settled]).toEqual([0, [], undefined])
    expect(lines().filter(l => l.outcome === 'error').map(l => [l.where, l.message])).toEqual([['transcript', 'the engine names the transcript of another conversation']])
  })
})
