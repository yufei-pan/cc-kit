// The decision as a pure function: every rule, the window's edges, and the order the facts are read in.
// Run: claude plugin test idle-compact
import { describe, expect, test } from 'claude-code/testing'

import {
  afterFork,
  afterThrow,
  coldBelow,
  commits,
  decide,
  isHit,
  judgeAsk,
  KEEP_CAP,
  KEEP_REASONS,
  keepAlive,
  MIN_TOKENS_DEFAULT,
  MIN_TOKENS_FLOOR,
  minTokens,
  PAUSED,
  SILENT_REASONS,
  WINDOW_CLOSES_MS,
  WINDOW_OPENS_MS,
} from '../hooks/decide'
import type { AskFacts, Facts, KeepFacts } from '../hooks/decide'

const MIN = 60_000
const SEC = 1_000
const STEP = 1_000_000 // when the last request went out

/** A session that should compact: idle 57 min, 250K tokens, nothing in the way. */
function ready(over: Partial<Facts> = {}): Facts {
  return {
    now: STEP + 57 * MIN,
    lastStep: STEP,
    decidedStep: undefined,
    off: false,
    ownWork: false,
    context: 250_000,
    minTokens: 200_000,
    draft: '',
    dialog: 'none',
    open: 'no',
    held: 'no',
    newestRequest: 0,
    ...over,
  }
}

/** What a tick knows before it has read anything. */
const bare = (over: Partial<Facts> = {}): Facts => ({
  now: STEP + 57 * MIN,
  lastStep: STEP,
  ...over,
})

const at = (ms: number) => ({ now: STEP + ms })

describe('the window', () => {
  test('the constants: it opens at 56 minutes (54, when Claude Code starts, plus its p95 of 117 s, to the whole minute) and closes at 59', () => {
    expect(WINDOW_OPENS_MS).toBe(56 * MIN)
    expect(WINDOW_CLOSES_MS).toBe(59 * MIN)
    expect(WINDOW_OPENS_MS).toBeGreaterThanOrEqual(54 * MIN + 116_700) // the measured p95 of Claude Code's own idle compaction
    expect(WINDOW_OPENS_MS).toBeLessThanOrEqual(57 * MIN) // so ours still starts well before the cache expires at 60
  })
  test('55:59 is too early', () => {
    expect(decide(ready(at(55 * MIN + 59 * SEC)))).toEqual({ do: 'wait' })
  })
  test('55:00, where Claude Code\'s own compaction may still be running (it takes up to about 2 minutes from 54:00), is too early', () => {
    expect(decide(ready(at(55 * MIN)))).toEqual({ do: 'wait' })
  })
  test('56:00 opens it', () => {
    expect(decide(ready(at(56 * MIN)))).toEqual({ do: 'compact' })
  })
  test('59:00 is still inside', () => {
    expect(decide(ready(at(59 * MIN)))).toEqual({ do: 'compact' })
  })
  test('59:01 is a missed window: skipped, compacting nothing, whatever else holds', () => {
    expect(decide(ready(at(59 * MIN + SEC)))).toEqual({ do: 'skip', reason: 'no-tick-in-window' })
  })
  test('hours later it is still only a missed window, and reads nothing but the off switches', () => {
    const facts = bare(at(5 * 60 * MIN))
    expect(decide(facts)).toEqual({ do: 'read', fact: 'off' })
    expect(decide({ ...facts, off: false })).toEqual({ do: 'skip', reason: 'no-tick-in-window' })
  })
  test('a missed window is judged before the size, which was never looked at: it is logged at any size', () => {
    expect(decide(bare({ ...at(61 * MIN), off: false }))).toEqual({ do: 'skip', reason: 'no-tick-in-window' })
    expect(decide(ready({ ...at(61 * MIN), context: 5_000 }))).toEqual({ do: 'skip', reason: 'no-tick-in-window' })
  })
  test('a clock that went backwards waits', () => {
    expect(decide(ready(at(-5 * MIN)))).toEqual({ do: 'wait' })
  })
})

describe('what keeps a tick waiting', () => {
  test('no main-loop request in this session yet', () => {
    expect(decide(ready({ lastStep: undefined }))).toEqual({ do: 'wait' })
  })
  test('the stretch is decided: nothing more happens in it, inside the window or after it', () => {
    expect(decide(ready({ decidedStep: STEP }))).toEqual({ do: 'wait' })
    expect(decide(ready({ decidedStep: STEP, ...at(59 * MIN) }))).toEqual({ do: 'wait' })
    expect(decide(ready({ decidedStep: STEP, ...at(70 * MIN) }))).toEqual({ do: 'wait' })
    expect(decide(bare({ decidedStep: STEP }))).toEqual({ do: 'wait' }) // and nothing is read
  })
  test('an earlier stretch\'s decision does not decide this one', () => {
    expect(decide(ready({ decidedStep: STEP - 90 * MIN }))).toEqual({ do: 'compact' })
  })
})

describe('the off switches', () => {
  test('not read yet from the window on: read them, before anything else', () => {
    expect(decide(ready({ off: undefined }))).toEqual({ do: 'read', fact: 'off' })
    expect(decide(ready({ off: undefined, ...at(65 * MIN) }))).toEqual({ do: 'read', fact: 'off' })
  })
  test('on: skip with the reason off, however the stretch stands (inside the window, after it)', () => {
    expect(decide(ready({ off: true }))).toEqual({ do: 'skip', reason: 'off' })
    expect(decide(ready({ off: true, ...at(65 * MIN) }))).toEqual({ do: 'skip', reason: 'off' })
  })
  test('not read before the window opens', () => {
    expect(decide(ready({ off: undefined, ...at(55 * MIN) }))).toEqual({ do: 'wait' })
  })
})

describe('when to fire', () => {
  test('everything holds: compact', () => {
    expect(decide(ready())).toEqual({ do: 'compact' })
  })
  test('the context not read yet: read it', () => {
    expect(decide(ready({ context: undefined }))).toEqual({ do: 'read', fact: 'context' })
  })
  test('no context figure (right after a compaction, or a /clear) is small too', () => {
    expect(decide(ready({ context: null }))).toEqual({ do: 'skip', reason: 'small' })
  })
  test('no context figure and no threshold read yet: the threshold is read, then it is small', () => {
    expect(decide(ready({ context: null, minTokens: undefined }))).toEqual({ do: 'read', fact: 'minTokens' })
  })
  test('the threshold not read yet: read it', () => {
    expect(decide(ready({ minTokens: undefined }))).toEqual({ do: 'read', fact: 'minTokens' })
  })
  test('below the threshold: skip', () => {
    expect(decide(ready({ context: 199_999 }))).toEqual({ do: 'skip', reason: 'small' })
  })
  test('at the threshold: compact', () => {
    expect(decide(ready({ context: 200_000 }))).toEqual({ do: 'compact' })
  })
  // Claude Code's own idle compaction runs on the one-hour cache only (its docs). On the 5-minute cache the context has been cold for 51 minutes at the window.
  test('on the 5-minute cache: skip as cold from the threshold up and in the band, before anything more is read; a small session stays silent', () => {
    expect(decide(ready({ fiveMinutes: true }))).toEqual({ do: 'skip', reason: 'cold' })
    expect(decide(ready({ fiveMinutes: true, context: 300_000, minTokens: 400_000 }))).toEqual({ do: 'skip', reason: 'cold' })
    expect(decide(ready({ fiveMinutes: true, draft: undefined }))).toEqual({ do: 'skip', reason: 'cold' })
    expect(decide(ready({ fiveMinutes: true, context: 199_999 }))).toEqual({ do: 'skip', reason: 'small' })
    expect(decide(ready({ fiveMinutes: false }))).toEqual({ do: 'compact' })
  })
  test('the draft not read yet: read it', () => {
    expect(decide(ready({ draft: undefined }))).toEqual({ do: 'read', fact: 'draft' })
  })
  test('a draft: skip', () => {
    expect(decide(ready({ draft: 'half a thought' }))).toEqual({ do: 'skip', reason: 'draft' })
  })
  test('a draft of spaces is still a draft', () => {
    expect(decide(ready({ draft: ' ' }))).toEqual({ do: 'skip', reason: 'draft' })
  })
  test('the dialog probe never runs over a draft', () => {
    expect(decide(ready({ draft: 'x', dialog: undefined }))).toEqual({ do: 'skip', reason: 'draft' })
  })
  test('the dialog not probed yet: probe it', () => {
    expect(decide(ready({ dialog: undefined }))).toEqual({ do: 'read', fact: 'dialog' })
  })
  test('a dialog open: skip', () => {
    expect(decide(ready({ dialog: 'open' }))).toEqual({ do: 'skip', reason: 'dialog' })
  })
  test('the box gave no clear answer: skip', () => {
    expect(decide(ready({ dialog: 'unknown' }))).toEqual({ do: 'skip', reason: 'prompt-unknown' })
  })
  test('whether it is open elsewhere not looked up yet: look it up, after the dialog and before the hold', () => {
    expect(decide(ready({ open: undefined, held: undefined }))).toEqual({ do: 'read', fact: 'open' })
  })
  test('open in another live process: skip, before the hold is asked', () => {
    expect(decide(ready({ open: 'yes', held: undefined }))).toEqual({ do: 'skip', reason: 'open-elsewhere' })
  })
  test('the session records could not be read through: skip', () => {
    expect(decide(ready({ open: 'unknown', held: undefined }))).toEqual({ do: 'skip', reason: 'open-unknown' })
  })
  test('a dialog or a draft is judged before the records are looked up', () => {
    expect(decide(ready({ dialog: 'open', open: undefined }))).toEqual({ do: 'skip', reason: 'dialog' })
    expect(decide(ready({ draft: 'x', open: undefined }))).toEqual({ do: 'skip', reason: 'draft' })
  })
  test('the hold not asked yet: ask', () => {
    expect(decide(ready({ held: undefined }))).toEqual({ do: 'read', fact: 'held' })
  })
  test('held: skip', () => {
    expect(decide(ready({ held: 'yes' }))).toEqual({ do: 'skip', reason: 'held' })
  })
  test('compact-hold could not be asked: skip, keeping a held context safe', () => {
    expect(decide(ready({ held: 'unknown' }))).toEqual({ do: 'skip', reason: 'hold-unknown' })
  })
  test('whether this copy is the older one is asked last, after the hold', () => {
    expect(decide(ready({ newestRequest: undefined }))).toEqual({ do: 'read', fact: 'newestRequest' })
    expect(decide(ready({ held: 'yes', newestRequest: undefined }))).toEqual({ do: 'skip', reason: 'held' })
  })
  test('an older copy of a session that went on elsewhere: skip', () => {
    const { lastStep } = ready() as { lastStep: number }
    expect(decide(ready({ newestRequest: lastStep + 1 }))).toEqual({ do: 'skip', reason: 'older-copy' })
    // Before this window's last request, or in its very millisecond: this window's own request, or one it has gone on after.
    expect(decide(ready({ newestRequest: lastStep - 1 }))).toEqual({ do: 'compact' })
    expect(decide(ready({ newestRequest: lastStep }))).toEqual({ do: 'compact' })
  })
})

describe('the order of the reads', () => {
  test('from nothing known, cheapest first, then compact', () => {
    const answers: Partial<Facts> = { off: false, ownWork: false, context: 250_000, minTokens: 200_000, draft: '', dialog: 'none', open: 'no', held: 'no', newestRequest: 0 }
    let facts = bare()
    const asked: string[] = []
    for (let i = 0; i < 20; i++) {
      // bounded: a fact that never gets an answer would be asked for again for good
      const action = decide(facts)
      if (action.do !== 'read') {
        expect(action).toEqual({ do: 'compact' })
        break
      }
      asked.push(action.fact)
      facts = { ...facts, [action.fact]: answers[action.fact] }
    }
    expect(asked).toEqual(['off', 'ownWork', 'context', 'minTokens', 'draft', 'dialog', 'open', 'held', 'newestRequest']) // no usage limit: the server's to refuse
  })
  test('a small session is never asked for its draft, dialog, session records or hold', () => {
    const facts = bare({ off: false, ownWork: false })
    expect(decide({ ...facts, context: 50_000, minTokens: 200_000 })).toEqual({ do: 'skip', reason: 'small' })
  })
  test('outside the window nothing is read', () => {
    expect(decide(bare(at(30 * MIN)))).toEqual({ do: 'wait' })
  })
})

describe("the session's own work", () => {
  test('own work skips the decision as own-work before the context is read', () => {
    expect(decide(bare({ off: false }))).toEqual({ do: 'read', fact: 'ownWork' })
    expect(decide(bare({ off: false, ownWork: true }))).toEqual({ do: 'skip', reason: 'own-work' }) // no context read
    expect(decide(ready({ ownWork: true }))).toEqual({ do: 'skip', reason: 'own-work' }) // whatever else holds
    expect(decide(ready({ ownWork: true, context: 40_000 }))).toEqual({ do: 'skip', reason: 'own-work' }) // at any size
    expect(decide(ready({ ownWork: true, context: null }))).toEqual({ do: 'skip', reason: 'own-work' })
    expect(decide(bare({ off: false, ownWork: false }))).toEqual({ do: 'read', fact: 'context' }) // none: the next check's read
  })
  test('the order: the off switches and a missed window come first', () => {
    expect(decide(bare({ ownWork: true }))).toEqual({ do: 'read', fact: 'off' })
    expect(decide(bare({ off: true, ownWork: true }))).toEqual({ do: 'skip', reason: 'off' })
    expect(decide(bare({ off: false, ownWork: true, ...at(61 * MIN) }))).toEqual({ do: 'skip', reason: 'no-tick-in-window' })
    expect(decide(bare({ off: false, ...at(61 * MIN) }))).toEqual({ do: 'skip', reason: 'no-tick-in-window' }) // not even asked
    expect(decide(bare({ off: false, ...at(55 * MIN) }))).toEqual({ do: 'wait' }) // nor before the window
  })
  test('own-work is logged, not silent: the log says why a session big enough to compact was kept', () => {
    expect(SILENT_REASONS.includes('own-work')).toBe(false)
  })
})

// Own work makes the decision wait. The stretch stays undecided, its window measured from the last cache
// read (the keep-alive's last fork, `lastRead`), so every window asks again, and the cap and the hold both come
// from this one decision.
describe('an own-work wait', () => {
  /** A stretch kept for own work: `n` forks out, the last at `last` minutes after the request. */
  const waiting = (last: number, n: number, over: Partial<Facts> = {}): Facts =>
    ready({ lastRead: STEP + last * MIN, forks: n, now: STEP + (last + 57) * MIN, ...over })

  test("the window is measured from the last cache read: 56:00 after the last fork opens it, 55:59 waits, 59:01 is missed", () => {
    const after = (ms: number) => decide(waiting(56, 1, { ownWork: true, now: STEP + 56 * MIN + ms }))
    expect(after(55 * MIN + 59 * SEC)).toEqual({ do: 'wait' })
    expect(after(56 * MIN)).toEqual({ do: 'skip', reason: 'own-work' })
    expect(after(59 * MIN)).toEqual({ do: 'skip', reason: 'own-work' })
    expect(after(59 * MIN + SEC)).toEqual({ do: 'skip', reason: 'no-tick-in-window' }) // the cache may have lapsed
  })
  test('no last read yet (no fork in this stretch): the request is the last read', () => {
    expect(decide(ready({ ownWork: true, lastRead: undefined }))).toEqual({ do: 'skip', reason: 'own-work' })
    expect(decide(ready({ lastRead: undefined, ...at(55 * MIN) }))).toEqual({ do: 'wait' })
  })
  test('own work is asked again at each window: still running, it waits again; gone, the stretch is decided as any', () => {
    expect(decide(waiting(56, 1, { ownWork: undefined }))).toEqual({ do: 'read', fact: 'ownWork' })
    expect(decide(waiting(56, 1, { ownWork: true }))).toEqual({ do: 'skip', reason: 'own-work' })
    expect(decide(waiting(56, 1, { ownWork: false }))).toEqual({ do: 'compact' }) // 250K, nothing in the way
    expect(decide(waiting(56, 1, { ownWork: false, context: 150_000 }))).toEqual({ do: 'skip', reason: 'small' })
    expect(decide(waiting(56, 1, { ownWork: false, draft: 'x' }))).toEqual({ do: 'skip', reason: 'draft' })
  })
  test('at the cap own work is no longer asked: the stretch is decided as any, at any size', () => {
    expect(decide(waiting(56 * KEEP_CAP, KEEP_CAP, { ownWork: undefined }))).toEqual({ do: 'compact' })
    expect(decide(waiting(56 * KEEP_CAP, KEEP_CAP, { ownWork: true }))).toEqual({ do: 'compact' }) // whatever still runs
    expect(decide(waiting(56 * KEEP_CAP, KEEP_CAP, { ownWork: true, context: 199_999 }))).toEqual({ do: 'skip', reason: 'small' })
    expect(decide(waiting(56 * KEEP_CAP, KEEP_CAP, { ownWork: true, context: 200_000 }))).toEqual({ do: 'compact' })
    expect(decide(waiting(56 * KEEP_CAP, KEEP_CAP, { ownWork: true, held: 'yes' }))).toEqual({ do: 'skip', reason: 'held' })
    // the fork before the cap still waits for own work
    expect(decide(waiting(56 * (KEEP_CAP - 1), KEEP_CAP - 1, { ownWork: true }))).toEqual({ do: 'skip', reason: 'own-work' })
  })
  test('the reads at the cap: off, then straight to the context', () => {
    const answers: Partial<Facts> = { off: false, context: 250_000, minTokens: 200_000, draft: '', dialog: 'none', open: 'no', held: 'no', newestRequest: 0 }
    let facts: Facts = { now: STEP + 56 * (KEEP_CAP + 1) * MIN, lastStep: STEP, lastRead: STEP + 56 * KEEP_CAP * MIN, forks: KEEP_CAP }
    const asked: string[] = []
    for (let i = 0; i < 20; i++) {
      const action = decide(facts)
      if (action.do !== 'read') {
        expect(action).toEqual({ do: 'compact' })
        break
      }
      asked.push(action.fact)
      facts = { ...facts, [action.fact]: answers[action.fact] }
    }
    expect(asked).toEqual(['off', 'context', 'minTokens', 'draft', 'dialog', 'open', 'held', 'newestRequest'])
  })
})

describe('which actions decide the stretch (commits)', () => {
  const reads = ['off', 'ownWork', 'context', 'minTokens', 'draft', 'dialog', 'open', 'held', 'newestRequest'] as const
  test('every skip but own-work, every read after own work, and the compaction', () => {
    expect(commits({ do: 'wait' })).toBe(false)
    expect(reads.map(fact => [fact, commits({ do: 'read', fact })])).toEqual([
      ['off', false], // asked before own work, which may make the stretch wait
      ['ownWork', false],
      ['context', true], // the decision proper: marked before the slow reads, so a reload's worker, which overlaps them, finds it decided
      ['minTokens', true],
      ['draft', true],
      ['dialog', true],
      ['open', true],
      ['held', true],
      ['newestRequest', true],
    ])
    expect(commits({ do: 'skip', reason: 'own-work' })).toBe(false) // the wait: asked again at the next window
    for (const reason of ['off', 'small', 'no-tick-in-window', 'draft', 'dialog', 'prompt-unknown', 'open-elsewhere', 'open-unknown', 'held', 'hold-unknown', 'older-copy'] as const) {
      expect([reason, commits({ do: 'skip', reason })]).toEqual([reason, true])
    }
    expect(commits({ do: 'skip', reason: 'error' })).toBe(true) // a read that failed
    expect(commits({ do: 'compact' })).toBe(true)
  })
})

describe('the reasons that end a stretch without a line', () => {
  test('are the mod being off and the session being small', () => {
    expect([...SILENT_REASONS].sort()).toEqual(['off', 'small'])
  })
})

describe('the threshold, read as Claude Code reads CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS', () => {
  // Claude Code's own figures (its docs), written as literals: a test that wrote them as the constants would pass whatever the constants were (a floor of
  // 50_000, say).
  test('the floor is 100000 and the default 200000, as in the engine', () => {
    expect(MIN_TOKENS_FLOOR).toBe(100_000)
    expect(MIN_TOKENS_DEFAULT).toBe(200_000)
  })
  const cases: [string | undefined, number][] = [
    [undefined, 200_000],
    ['300000', 300_000],
    [' 300000 ', 300_000],
    ['+300000', 300_000],
    ['100000', 100_000],
    ['50000', 100_000], // under the floor
    ['1', 100_000],
    ['2e5', 200_000],
    ['3E5', 300_000], // an upper-case E too
    ['3e+5', 300_000], // and a signed exponent
    ['1.5e5', 150_000],
    ['250_000', 250_000],
    ['250,000', 250_000],
    ['250 000', 250_000],
    ['250\u00A0000', 250_000], // a no-break space
    ['250\u202F000', 250_000], // a narrow no-break space
    ['250,000 000', 200_000], // one separator throughout, not a mix
    ['1,500,000', 1_500_000],
    ['1234,567', 200_000], // a first group of four digits is no grouping
    ['0', 200_000], // not a whole number of at least 1: unset
    ['-5', 200_000],
    ['1.5', 200_000],
    ['250.000', 200_000], // a `.` groups nothing: not 250000
    ['1.5e0', 200_000],
    ['1e400', 200_000],
    ['25_00', 200_000],
    ['250k', 200_000],
    ['abc', 200_000],
    ['', 200_000],
  ]
  for (const [raw, want] of cases) {
    // Non-ASCII characters are spelled out, so a no-break space doesn't read as a plain one in the test's name.
    const shown = JSON.stringify(raw)?.replace(/[^\x20-\x7e]/g, c => `\\u${c.charCodeAt(0).toString(16).padStart(4, '0')}`)
    test(`${shown} is ${want}`, () => {
      expect(minTokens(raw)).toBe(want)
    })
  }
})

describe('which skips start the keep-alive', () => {
  test('the safe ones: a draft, a dialog (a question or permission prompt), a hold, Claude Code refusing the compaction, and the band under a raised threshold', () => {
    expect([...KEEP_REASONS].sort()).toEqual(['blocked', 'dialog', 'draft', 'held', 'own-work', 'refused', 'under-threshold'])
  })
  test('own-work is a keep reason: the session waits for its own subagent or shell, whose hand-back then reads the context from the cache', () => {
    expect(KEEP_REASONS.includes('own-work')).toBe(true)
  })
  test('none after a skip as open-elsewhere or older-copy, a check that could not tell, a missed window, or for a session that never was a candidate', () => {
    for (const reason of ['open-elsewhere', 'older-copy', 'prompt-unknown', 'open-unknown', 'hold-unknown', 'error', 'no-tick-in-window', 'off', 'small']) {
      expect(KEEP_REASONS.includes(reason)).toBe(false)
    }
  })
})

describe('the keep-alive', () => {
  /** The decision's tick of a stretch skipped on a draft: no fork yet, the last read is the request, everything holds. */
  const kept = (over: Partial<KeepFacts> = {}): KeepFacts => ({
    now: STEP + 56 * MIN,
    lastStep: STEP,
    keep: { step: STEP, last: STEP, n: 0 },
    off: false,
    context: 250_000,
    minTokens: 200_000,
    open: 'no',
    ...over,
  })
  /** A later tick, after the first fork at 56 minutes: nothing read yet. */
  const later = (now: number, n = 1): KeepFacts => ({ now: STEP + now, lastStep: STEP, keep: { step: STEP, last: STEP + 56 * MIN, n } })

  test("the first fork comes in the decision's own tick: the window is measured from the request", () => {
    expect(keepAlive(kept())).toEqual({ do: 'fork' })
  })
  test('no keep-alive, or one that stopped: wait', () => {
    expect(keepAlive(kept({ keep: undefined }))).toEqual({ do: 'wait' })
    expect(keepAlive(kept({ keep: null }))).toEqual({ do: 'wait' })
  })
  test("a new request since: wait, and read nothing (the keep-alive was the old stretch's)", () => {
    expect(keepAlive({ ...later(112 * MIN), lastStep: STEP + 80 * MIN })).toEqual({ do: 'wait' })
    expect(keepAlive({ ...later(112 * MIN), lastStep: undefined })).toEqual({ do: 'wait' })
  })
  test('the window is the decision\'s, measured from the last read: 55:59 waits, 56:00 and 59:00 fork, 59:01 is missed', () => {
    const at = (ms: number) => keepAlive({ ...later(56 * MIN + ms), off: false, context: 250_000, minTokens: 200_000, open: 'no' })
    expect(at(55 * MIN + 59 * SEC)).toEqual({ do: 'wait' })
    expect(at(56 * MIN)).toEqual({ do: 'fork' })
    expect(at(59 * MIN)).toEqual({ do: 'fork' })
    expect(at(59 * MIN + SEC)).toEqual({ do: 'stop', reason: 'missed-window' })
  })
  test('outside the window nothing is read', () => {
    expect(keepAlive(later(60 * MIN))).toEqual({ do: 'wait' })
  })
  test('a missed window reads only the off switches: the entry may have lapsed, whatever the size', () => {
    expect(keepAlive(later(56 * MIN + 61 * MIN))).toEqual({ do: 'read', fact: 'off' })
    expect(keepAlive({ ...later(56 * MIN + 61 * MIN), off: false })).toEqual({ do: 'stop', reason: 'missed-window' })
  })
  test('an off switch turned on since the decision stops it, silently, before anything else is asked or judged', () => {
    expect(keepAlive(kept({ off: undefined }))).toEqual({ do: 'read', fact: 'off' })
    expect(keepAlive(kept({ off: true }))).toEqual({ do: 'stop', reason: 'off' })
    expect(keepAlive({ ...later(112 * MIN), off: true })).toEqual({ do: 'stop', reason: 'off' }) // nothing else read
    // a cap or a missed window would have a line of its own, and the mod says nothing while a switch is on
    expect(keepAlive(kept({ off: true, keep: { step: STEP, last: STEP, n: KEEP_CAP } }))).toEqual({ do: 'stop', reason: 'off' })
    expect(keepAlive({ ...later(56 * MIN + 61 * MIN), off: true })).toEqual({ do: 'stop', reason: 'off' })
    expect(keepAlive(kept({ off: true, open: 'yes', context: null }))).toEqual({ do: 'stop', reason: 'off' })
  })
  test('the off switches are read at the window only: before it nothing is read, and a new request ends the keep-alive first', () => {
    expect(keepAlive(later(60 * MIN))).toEqual({ do: 'wait' })
    expect(keepAlive({ ...later(112 * MIN), lastStep: STEP + 80 * MIN })).toEqual({ do: 'wait' })
  })
  test('the cap: the last fork it allows goes out, and at the window after it the keep-alive stops', () => {
    expect(keepAlive(kept({ keep: { step: STEP, last: STEP, n: KEEP_CAP - 1 } }))).toEqual({ do: 'fork' })
    expect(keepAlive(kept({ keep: { step: STEP, last: STEP, n: KEEP_CAP } }))).toEqual({ do: 'stop', reason: 'cap' })
    expect(keepAlive(later(60 * MIN, KEEP_CAP))).toEqual({ do: 'wait' }) // not before that window
    expect(keepAlive({ ...later(56 * MIN + 61 * MIN, KEEP_CAP), off: false })).toEqual({ do: 'stop', reason: 'cap' }) // the stretch's own end comes first
  })
  // The value itself: its reason is the measurement in the constant's comment (decide.ts, KEEP_CAP).
  test('the cap is 13, the measured best: a change of it needs a new measurement', () => {
    expect(KEEP_CAP).toBe(13)
  })
  test('the cap is under the break-even: 19 forks and the read on return cost one cold re-send', () => {
    expect(KEEP_CAP).toBeGreaterThanOrEqual(1)
    expect(KEEP_CAP).toBeLessThanOrEqual(19)
  })
  test('the context, read before each fork: none or under the threshold stops, silently', () => {
    expect(keepAlive({ ...later(112 * MIN), off: false })).toEqual({ do: 'read', fact: 'context' })
    expect(keepAlive({ ...later(112 * MIN), off: false, context: 250_000 })).toEqual({ do: 'read', fact: 'minTokens' })
    expect(keepAlive({ ...later(112 * MIN), off: false, context: null, minTokens: 200_000 })).toEqual({ do: 'stop', reason: 'small' })
    expect(keepAlive(kept({ context: null }))).toEqual({ do: 'stop', reason: 'small' })
    expect(keepAlive(kept({ context: 199_999 }))).toEqual({ do: 'stop', reason: 'small' })
    expect(keepAlive(kept({ context: 200_000 }))).toEqual({ do: 'fork' })
  })
  // `Keep` has no `work`. Whether the stretch waits for its own work is the tick's decision (register.ts passes
  // `work`: true only when that tick's decision answered own work), so a keep that a reload left can't claim it.
  test('a fork for own work (the tick\'s decision answered it) goes out under the threshold and stops as small only when the context figure is gone', () => {
    const keep = { step: STEP, last: STEP, n: 0 }
    expect(keepAlive(kept({ keep, work: true, context: 40_000 }))).toEqual({ do: 'fork' })
    expect(keepAlive(kept({ keep, work: true, context: 199_999 }))).toEqual({ do: 'fork' })
    expect(keepAlive(kept({ keep, work: true, context: null }))).toEqual({ do: 'stop', reason: 'small' }) // Claude Code compacted
    expect(keepAlive({ ...later(112 * MIN), work: true, off: false, context: 40_000, minTokens: 200_000, open: 'no' })).toEqual({ do: 'fork' })
  })
  test('without `work` it stops under the threshold: a keep of a decided stretch, one a reload left, and one whose stored value has a `work` of its own', () => {
    expect(keepAlive(kept({ context: 199_999 }))).toEqual({ do: 'stop', reason: 'small' })
    expect(keepAlive(kept({ work: false, context: 199_999 }))).toEqual({ do: 'stop', reason: 'small' }) // not asked: a later skip
    expect(keepAlive(kept({ keep: { step: STEP, last: STEP, n: 0, work: true } as never, context: 199_999 }))).toEqual({ do: 'stop', reason: 'small' }) // a key the type does not name is ignored
    expect(keepAlive(kept({ context: 200_000 }))).toEqual({ do: 'fork' })
  })
  test('own work changes nothing else: a missed window, another process and the switches stop it as any', () => {
    expect(keepAlive(kept({ work: true, context: 40_000, now: STEP + 60 * MIN }))).toEqual({ do: 'stop', reason: 'missed-window' })
    expect(keepAlive(kept({ work: true, context: 40_000, open: 'yes' }))).toEqual({ do: 'stop', reason: 'open-elsewhere' })
    expect(keepAlive(kept({ work: true, off: true }))).toEqual({ do: 'stop', reason: 'off' })
  })
  // The cap ends every keep-alive. An own-work wait never meets it here: at its cap the decision asks no more for own
  // work and decides the stretch as any (an own-work wait, above), so a session over the threshold is compacted there.
  test('the cap ends a keep-alive whatever it was kept for: the keep-alive has no compaction of its own', () => {
    for (const work of [true, false]) {
      expect(keepAlive(kept({ work, keep: { step: STEP, last: STEP, n: KEEP_CAP } }))).toEqual({ do: 'stop', reason: 'cap' })
      expect(keepAlive(kept({ work, keep: { step: STEP, last: STEP, n: KEEP_CAP - 1 }, context: 200_000 }))).toEqual({ do: 'fork' })
    }
  })
  test('another process, looked up before each fork: open stops with open-elsewhere, unknown with open-unknown', () => {
    expect(keepAlive(kept({ open: undefined }))).toEqual({ do: 'read', fact: 'open' })
    expect(keepAlive(kept({ open: 'yes' }))).toEqual({ do: 'stop', reason: 'open-elsewhere' })
    expect(keepAlive(kept({ open: 'unknown' }))).toEqual({ do: 'stop', reason: 'open-unknown' })
  })
  test('the reads in order: the off switches, the context, the threshold, the session records, then the fork: whether this copy is the older one is not asked', () => {
    const answers: Partial<KeepFacts> = { off: false, context: 250_000, minTokens: 200_000, open: 'no' }
    let facts = later(112 * MIN)
    const asked: string[] = []
    for (let i = 0; i < 10; i++) {
      const action = keepAlive(facts)
      if (action.do !== 'read') {
        expect(action).toEqual({ do: 'fork' })
        break
      }
      asked.push(action.fact)
      facts = { ...facts, [action.fact]: answers[action.fact] }
    }
    expect(asked).toEqual(['off', 'context', 'minTokens', 'open'])
  })
  test('a small context is never looked up in the session records', () => {
    expect(keepAlive({ ...later(112 * MIN), off: false, context: 50_000, minTokens: 200_000 })).toEqual({ do: 'stop', reason: 'small' })
  })
  test('on the 5-minute cache it stops as cold before a fork, one kept for own work at any size too', () => {
    expect(keepAlive(kept({ fiveMinutes: true }))).toEqual({ do: 'stop', reason: 'cold' })
    expect(keepAlive(kept({ fiveMinutes: true, work: true, context: 40_000 }))).toEqual({ do: 'stop', reason: 'cold' })
    expect(keepAlive(kept({ fiveMinutes: false }))).toEqual({ do: 'fork' })
  })
  test('the fixed prompt, word for word', () => {
    expect(PAUSED).toBe('The conversation is paused. Do not continue the task. Do not call any tools: none exist. Output only a single period.')
  })
})

describe("a fork's result", () => {
  const usage = (read: number, write: number) => ({ input_tokens: 41, output_tokens: 3, cache_read_input_tokens: read, cache_creation_input_tokens: write })
  /** A fork's usage with what it sent uncached (`input_tokens`) too. */
  const sent = (read: number, write: number, input: number) => ({ input_tokens: input, output_tokens: 3, cache_read_input_tokens: read, cache_creation_input_tokens: write })
  const C = 250_000

  // No floor under the half-read test. A small context's cold fork (the keep-alive keeps one warm while the session's
  // own work runs) reads the shared system prefix, which can pass half of it; it is called kept, and what it didn't read it
  // wrote, so the next fork is a true hit: one cache write, no runaway.
  test('a cold fork of a small context that read the shared prefix passes the half-read test: kept, and it wrote the rest', () => {
    expect(isHit(usage(26_000, 14_000), 40_000)).toBe(true) // 26K of 40K read, 14K written
    expect(afterFork({ isAnswered: true, text: '.', usage: usage(26_000, 14_000) }, 40_000)).toBe('kept')
    expect(isHit(usage(40_000, 0), 40_000)).toBe(true) // the next fork: the whole context from the cache
    expect(isHit(usage(42_903, 17_097), 60_000)).toBe(true) // the largest shared prefix measured, on a 60K context
    // a context a little over twice the prefix is told apart again: the cold read is under half of it
    expect(isHit(usage(26_000, 36_000), 62_000)).toBe(false)
    expect(afterFork({ isAnswered: true, text: '.', usage: usage(26_000, 36_000) }, 62_000)).toBe('cold')
  })
  test('a warm fork of a small context is a hit at any size: an own-work keep-alive under 50K stays kept', () => {
    expect(isHit(usage(39_900, 100), 40_000)).toBe(true)
    expect(isHit(usage(20_000, 19_999), 40_000)).toBe(true) // the edges: half read, under half written
    expect(isHit(usage(19_999, 0), 40_000)).toBe(false)
    expect(isHit(usage(20_000, 20_000), 40_000)).toBe(false)
  })

  test('a hit reads at least half the context and writes under half', () => {
    expect(isHit(usage(249_800, 160), C)).toBe(true)
    expect(isHit(usage(125_000, 124_999), C)).toBe(true) // the edges
    expect(isHit(usage(124_999, 0), C)).toBe(false)
    expect(isHit(usage(125_000, 125_000), C)).toBe(false)
  })
  test('a cold fork reads only the shared system prefix', () => {
    expect(isHit(usage(26_000, 224_000), C)).toBe(false)
  })
  test('a cold fork that tried a tool wrote the context, then read it: its summed read would pass, its write does not', () => {
    expect(isHit(usage(276_000, 224_000), C)).toBe(false)
  })
  test('answered and warm: kept; answered and cold: cold', () => {
    expect(afterFork({ isAnswered: true, text: '.', usage: usage(249_800, 160) }, C)).toBe('kept')
    expect(afterFork({ isAnswered: true, text: '.', usage: usage(26_000, 224_000) }, C)).toBe('cold')
  })
  test('cold is a fork that wrote half the context or more, whatever it read', () => {
    expect(afterFork({ isAnswered: true, text: '.', usage: usage(26_000, 125_000) }, C)).toBe('cold') // the edge
    expect(afterFork({ isAnswered: false, reason: 'empty-reply', usage: usage(276_000, 224_000) }, C)).toBe('cold') // a tool tried: wrote, then read
  })
  test('a miss that sent half the context or more uncached is `uncached`, not cold: the cache was warm, most of the context went uncached', () => {
    // live, Opus in auto mode: a last message of two file reads, 61% of an 85K context (a warm cache all the same)
    expect(afterFork({ isAnswered: true, text: '.', usage: { input_tokens: 51_872, output_tokens: 3, cache_read_input_tokens: 32_978, cache_creation_input_tokens: 276 } }, 85_087)).toBe('uncached')
    expect(afterFork({ isAnswered: true, text: '.', usage: sent(124_999, 1, 125_000) }, C)).toBe('uncached') // the edges
    expect(afterFork({ isAnswered: true, text: '.', usage: sent(124_999, 2, 124_999) }, C)).toBe('cold')
    expect(afterFork({ isAnswered: false, reason: 'empty-reply', usage: sent(26_000, 160, 223_840) }, C)).toBe('uncached')
  })
  test('a miss that sent under half uncached is cold, whatever it wrote: the entry had lapsed', () => {
    expect(afterFork({ isAnswered: true, text: '.', usage: sent(26_000, 0, 41) }, C)).toBe('cold') // under half accounted for: no sign of a warm entry
    expect(afterFork({ isAnswered: true, text: '.', usage: usage(124_999, 124_999) }, C)).toBe('cold') // wrote half the context, less one
  })
  test('no text but warm: kept; no text and cold: cold', () => {
    expect(afterFork({ isAnswered: false, reason: 'empty-reply', usage: usage(249_800, 160) }, C)).toBe('kept')
    expect(afterFork({ isAnswered: false, reason: 'empty-reply', usage: usage(26_000, 224_000) }, C)).toBe('cold')
  })
  test('nothing to judge is an error, even with the usage of a request before it', () => {
    expect(afterFork({ isAnswered: false, reason: 'api-error', status: 529, error: 'overloaded', usage: usage(249_800, 160) }, C)).toBe('error')
    expect(afterFork({ isAnswered: false, reason: 'aborted', usage: usage(249_800, 160) }, C)).toBe('error')
    expect(afterFork({ isAnswered: false, reason: 'nothing-to-fork' }, C)).toBe('error')
  })
})

describe('the ask', () => {
  const P = '/work/proj/docs/progress.md'
  /** An ask that should be accepted: the main session, a file, not held, 250K. */
  const ok = (over: Partial<AskFacts> = {}): AskFacts => ({ progress: P, file: true, held: 'no', context: 250_000, minTokens: 200_000, ...over })

  test('everything holds: accept', () => {
    expect(judgeAsk(ok())).toEqual({ do: 'accept' })
  })
  test('a subagent is refused before anything is read, whatever else holds', () => {
    expect(judgeAsk({ agentId: 'a1', progress: undefined })).toEqual({ do: 'refuse', code: 'subagent' })
    expect(judgeAsk(ok({ agentId: 'a1' }))).toEqual({ do: 'refuse', code: 'subagent' })
  })
  test('no path, a path that is not a string, or a relative one: refused before the file is looked at', () => {
    for (const progress of [undefined, null, 7, ['/a'], '', 'docs/progress.md', './progress.md', '~/progress.md']) {
      expect(judgeAsk({ progress })).toEqual({ do: 'refuse', code: 'path' })
    }
  })
  test('an absolute path is looked at; one that is not a file is refused', () => {
    expect(judgeAsk({ progress: P })).toEqual({ do: 'read', fact: 'file' })
    expect(judgeAsk(ok({ file: false, held: undefined }))).toEqual({ do: 'refuse', code: 'path' })
  })
  test('the hold, after the path: held and unknown are refused, each with its own code', () => {
    expect(judgeAsk({ progress: P, file: true })).toEqual({ do: 'read', fact: 'held' })
    expect(judgeAsk(ok({ held: 'yes', context: undefined }))).toEqual({ do: 'refuse', code: 'held' })
    expect(judgeAsk(ok({ held: 'unknown', context: undefined }))).toEqual({ do: 'refuse', code: 'hold-unknown' })
  })
  test('the size, last: under the threshold or no figure is small; at it, accepted', () => {
    expect(judgeAsk(ok({ context: undefined, minTokens: undefined }))).toEqual({ do: 'read', fact: 'context' })
    expect(judgeAsk(ok({ minTokens: undefined }))).toEqual({ do: 'read', fact: 'minTokens' })
    expect(judgeAsk(ok({ context: 199_999 }))).toEqual({ do: 'refuse', code: 'small' })
    expect(judgeAsk(ok({ context: null }))).toEqual({ do: 'refuse', code: 'small' })
    expect(judgeAsk(ok({ context: 200_000 }))).toEqual({ do: 'accept' })
  })
  test('the threshold is the one read (CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS), not a constant: the floor (it, or 200K under a raised one) refuses under it and accepts from it', () => {
    expect(judgeAsk(ok({ context: 99_999, minTokens: 100_000 }))).toEqual({ do: 'refuse', code: 'small' })
    expect(judgeAsk(ok({ context: 100_000, minTokens: 100_000 }))).toEqual({ do: 'accept' })
    // a threshold raised above 200K: the floor stays at 200K (coldBelow), so an ask under the threshold is taken
    expect(judgeAsk(ok({ context: 199_999, minTokens: 300_000 }))).toEqual({ do: 'refuse', code: 'small' })
    expect(judgeAsk(ok({ context: 250_000, minTokens: 300_000 }))).toEqual({ do: 'accept' })
    expect(judgeAsk(ok({ context: 300_000, minTokens: 300_000 }))).toEqual({ do: 'accept' })
  })
  test('the reads in order, from nothing known: the file, the hold, the context, the threshold', () => {
    const answers: Partial<AskFacts> = { file: true, held: 'no', context: 250_000, minTokens: 200_000 }
    let facts: AskFacts = { progress: P }
    const asked: string[] = []
    for (let i = 0; i < 10; i++) {
      const action = judgeAsk(facts)
      if (action.do !== 'read') {
        expect(action).toEqual({ do: 'accept' })
        break
      }
      asked.push(action.fact)
      facts = { ...facts, [action.fact]: answers[action.fact] }
    }
    expect(asked).toEqual(['file', 'held', 'context', 'minTokens'])
  })
})

describe('a compaction call that threw, for an ask', () => {
  // The engine's words, as a mod caught them live (2.1.325; the plugin's name comes first).
  test('a turn running (a prompt of the person\'s queued in the asking turn) is busy, in either of its two texts', () => {
    expect(
      afterThrow(
        'idle-compact: $.session.compact: a turn is running (t1); the conversation compacts between turns, so call it from turn.complete or later',
      ),
    ).toBe('busy')
    // the turn holds the guard but isn't bound yet (live, 2026-11-14: the queued turn began during the hold's check). Also the
    // text at a usage-limit cut-off while Claude Code's wait dialog is open (seen live): that ask is put back, with no wake-up.
    expect(afterThrow('idle-compact: $.session.compact: a turn is in flight; the conversation compacts between turns')).toBe('busy')
  })
  // A turn that begins while the summary is made (not documented; check it after an update). It is a turn that isn't the agent's, so the ask is put
  // back for that turn's end; read as `refused`, it would wake the agent with "did not run" and drop the ask.
  test('a newer turn that began during the summary is busy: the ask is put back for that turn\'s end', () => {
    expect(afterThrow('idle-compact: $.session.compact: a newer turn began before the compaction could be applied')).toBe('busy')
    expect(afterThrow('a newer turn began before the compaction could be applied')).toBe('busy')
  })
  test('an Esc during it is canceled', () => {
    expect(afterThrow('idle-compact: $.session.compact: Compaction canceled.')).toBe('canceled')
  })
  test('anything else is refused', () => {
    for (const message of [
      'idle-compact: $.session.compact: this kind of session cannot be compacted from a mod; send /compact as a prompt',
      'another turn is driving the conversation, which compacts between turns',
      'too few messages to compact',
      // At a usage limit with no wait dialog open: the did-not-run wake-up goes out; where Claude Code continues that turn itself
      // at the reset (autoContinueAtUsageLimit), that runs too. Not busy: put back, the ask would wait on a limit that no turn end clears. (With the dialog open the call
      // is refused as "a turn is in flight", which is busy: see the test above.)
      'idle-compact: $.session.compact: the request for the summary was refused at the usage limit',
      // words that begin or contain part of the cancel's, and aren't it: only the person's Esc is silent
      'idle-compact: $.session.compact: Compaction failed: the summary came back empty',
      'idle-compact: $.session.compact: Compaction canceled by a hook',
      'idle-compact: $.session.compact: the request was canceled.',
      'no implementation for session.compact',
      '',
    ]) {
      expect(afterThrow(message)).toBe('refused')
    }
  })
})

// A threshold raised above 200K moves only where idle compaction starts (coldBelow): from 200K to under the threshold (the band)
// a stretch is skipped as `under-threshold` and kept warm, and an ask is taken. A lowered threshold keeps its own floor (the
// last two values of coldBelow's test); its decision is pinned in register.test.ts ('reads the threshold from
// CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS').
describe('a threshold raised above 200K: the band', () => {
  const RAISED = 400_000
  const band = (over: Partial<Facts> = {}) => ready({ minTokens: RAISED, ...over })
  test('the floor is the threshold, or 200K under a raised one: never above 200K, and the lowered and default thresholds keep their own', () => {
    expect(coldBelow(400_000)).toBe(200_000)
    expect(coldBelow(200_001)).toBe(200_000)
    expect(coldBelow(200_000)).toBe(200_000)
    expect(coldBelow(150_000)).toBe(150_000)
    expect(coldBelow(100_000)).toBe(100_000)
  })
  test('the edges at 400000: 199,999 small; 200,000 and 399,999 under-threshold; 400,000 goes on to the draft; no figure small', () => {
    expect(decide(band({ context: 199_999 }))).toEqual({ do: 'skip', reason: 'small' })
    expect(decide(band({ context: 200_000 }))).toEqual({ do: 'skip', reason: 'under-threshold' })
    expect(decide(band({ context: 399_999 }))).toEqual({ do: 'skip', reason: 'under-threshold' })
    expect(decide(band({ context: 400_000, draft: undefined }))).toEqual({ do: 'read', fact: 'draft' })
    expect(decide(band({ context: 400_000 }))).toEqual({ do: 'compact' })
    expect(decide(band({ context: null }))).toEqual({ do: 'skip', reason: 'small' })
  })
  test('in the band nothing after the size is read: not the draft, the dialog, the session records or the hold (nothing is compacted)', () => {
    const facts = bare({ off: false, ownWork: false, context: 300_000, minTokens: RAISED })
    expect(decide(facts)).toEqual({ do: 'skip', reason: 'under-threshold' })
  })
  test('own work comes first, as at any size; a missed window is still a missed window', () => {
    expect(decide(band({ context: 300_000, ownWork: true }))).toEqual({ do: 'skip', reason: 'own-work' })
    expect(decide(band({ context: 300_000, ...at(61 * MIN) }))).toEqual({ do: 'skip', reason: 'no-tick-in-window' })
  })
  test('it decides the stretch, as any skip', () => {
    expect(commits({ do: 'skip', reason: 'under-threshold' })).toBe(true)
  })
  test('it is logged and kept warm: a keep reason, not a silent one', () => {
    expect(KEEP_REASONS.includes('under-threshold')).toBe(true)
    expect(SILENT_REASONS.includes('under-threshold')).toBe(false)
  })
  test('an own-work wait whose work is gone is under-threshold in the band; at its cap too, where the keep-alive, at the cap, stops', () => {
    const waiting = (last: number, n: number, over: Partial<Facts> = {}): Facts =>
      band({ context: 300_000, lastRead: STEP + last * MIN, forks: n, now: STEP + (last + 57) * MIN, ...over })
    expect(decide(waiting(56, 1, { ownWork: false }))).toEqual({ do: 'skip', reason: 'under-threshold' })
    expect(decide(waiting(56 * KEEP_CAP, KEEP_CAP, { ownWork: true }))).toEqual({ do: 'skip', reason: 'under-threshold' })
    const capped: KeepFacts = { now: STEP + 56 * (KEEP_CAP + 1) * MIN, lastStep: STEP, keep: { step: STEP, last: STEP + 56 * KEEP_CAP * MIN, n: KEEP_CAP }, off: false, context: 300_000, minTokens: RAISED, open: 'no' }
    expect(keepAlive(capped)).toEqual({ do: 'stop', reason: 'cap' })
  })
  test("the keep-alive goes on down to 200K, not to the threshold: 199,999 stops (silently), 200,000 and 399,999 fork", () => {
    const kept = (context: number | null): KeepFacts => ({ now: STEP + 56 * MIN, lastStep: STEP, keep: { step: STEP, last: STEP, n: 0 }, off: false, context, minTokens: RAISED, open: 'no' })
    expect(keepAlive(kept(199_999))).toEqual({ do: 'stop', reason: 'small' })
    expect(keepAlive(kept(200_000))).toEqual({ do: 'fork' })
    expect(keepAlive(kept(399_999))).toEqual({ do: 'fork' })
    expect(keepAlive(kept(null))).toEqual({ do: 'stop', reason: 'small' })
  })
  test('an ask is taken from 200K: 200,000 accepted, 199,999 and no figure refused as small', () => {
    const ask = (context: number | null) => judgeAsk({ progress: '/work/proj/docs/progress.md', file: true, held: 'no', context, minTokens: RAISED })
    expect(ask(200_000)).toEqual({ do: 'accept' })
    expect(ask(399_999)).toEqual({ do: 'accept' })
    expect(ask(199_999)).toEqual({ do: 'refuse', code: 'small' })
    expect(ask(null)).toEqual({ do: 'refuse', code: 'small' })
  })
})
