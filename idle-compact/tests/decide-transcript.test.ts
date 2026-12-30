// Pure tests of decide.ts's transcript and record readers: the transcript's newest main-thread assistant line, a usage-limit
// line's form, and the ask's record. Run: claude plugin test idle-compact
import { describe, expect, test } from 'claude-code/testing'

import { isOwed, newestMainLine, openRecordOf } from '../hooks/decide'
import type { AskRecord, MainLine } from '../hooks/decide'
const SEC = 1_000
const ID = 'aaaaaaaa-1111-2222-3333-444444444444'

/** A transcript line as Claude Code writes it (keys and value types as found on 2.1.326; text and ids made up). */
const line = (over: Record<string, unknown> = {}) =>
  JSON.stringify({ parentUuid: 'p', isSidechain: false, type: 'assistant', uuid: 'u-1', timestamp: '2026-01-02T03:49:58.617Z', message: { role: 'assistant', content: [{ type: 'text', text: 'done' }] }, ...over })
const T = Date.parse('2026-01-02T03:49:58.617Z')
const bookkeeping = [
  JSON.stringify({ type: 'system', subtype: 'turn_duration', isSidechain: false, timestamp: '2026-01-02T03:50:00.000Z' }),
  JSON.stringify({ type: 'queue-operation', operation: 'enqueue', timestamp: '2026-01-02T03:50:01.000Z', content: 'a "type":"assistant" in words' }),
  JSON.stringify({ type: 'user', isSidechain: false, timestamp: '2026-01-02T03:50:02.000Z', message: { role: 'user', content: 'go on' } }),
  JSON.stringify({ type: 'last-prompt', lastPrompt: 'go on' }),
  JSON.stringify({ type: 'file-history-snapshot', snapshot: {} }),
]

describe("the transcript's newest main-thread assistant line (newestMainLine)", () => {
  test('the newest type assistant line with isSidechain false wins over later system, queue-operation, user and bookkeeping lines', () => {
    const text = [line({ uuid: 'old', timestamp: '2026-01-02T03:40:00.000Z' }), line(), ...bookkeeping].join('\n') + '\n'
    expect(newestMainLine(text, true)).toEqual({ uuid: 'u-1', at: T, cut: false })
  })
  test("a synthetic error line counts (an API error, a refused sign-in: a request ran)", () => {
    const failed = line({ uuid: 'err', isApiErrorMessage: true, error: 'authentication_failed', message: { model: '<synthetic>', role: 'assistant', content: [{ type: 'text', text: 'the sign-in was refused' }] } })
    expect(newestMainLine([line(), failed].join('\n') + '\n', true)?.uuid).toBe('err')
  })
  // Claude Code 2.1.353 writes such a line at a start (with `isApiErrorMessage` false): no request ran for it.
  test("a synthetic line that is no API error is passed over: a cut-off before it stays the newest line, and an open record older than it stays owed", () => {
    const own = line({ uuid: 'own', timestamp: '2026-01-02T04:00:00.000Z', isApiErrorMessage: false, message: { model: '<synthetic>', role: 'assistant', usage: { input_tokens: 0, output_tokens: 0 }, content: [{ type: 'text', text: 'nothing to answer' }] } })
    const cut = line({ uuid: 'cut', isApiErrorMessage: true, apiError: 'usage_limit_reached', quotaLimits: { rateLimitType: 'seven_day', resetsAt: 1800000000 } })
    expect(newestMainLine(`${cut}\n${own}\n`, true)).toEqual({ uuid: 'cut', at: T, cut: true })
    const asked = { progress: '/p.md', session: 's', at: T + 1_000, why: 'compacted' as const, wake: 'go on' } // after the last request, before Claude Code's line
    expect(isOwed(asked, newestMainLine(`${line()}\n${own}\n`, true))).toBe(true)
  })
  test('a user line that holds an "assistant" value inside is passed over: its own type decides, not the cheap look', () => {
    const user = JSON.stringify({ type: 'user', isSidechain: false, timestamp: '2026-01-02T03:50:03.000Z', message: { role: 'user', content: 'x' }, toolUseResult: { type: 'assistant' } })
    expect(newestMainLine(`${line()}\n${user}\n`, true)?.uuid).toBe('u-1')
  })
  test('a sidechain line is passed over, and so is one with no isSidechain or another type', () => {
    const text = [line(), line({ uuid: 'side', isSidechain: true }), line({ uuid: 'none', isSidechain: undefined }), line({ uuid: 'prog', type: 'progress' })].join('\n') + '\n'
    expect(newestMainLine(text, true)?.uuid).toBe('u-1')
  })
  test('a torn last line is passed over, even one that would parse', () => {
    const whole = line({ uuid: 'whole' })
    expect(newestMainLine(`${line()}\n${whole.slice(0, 40)}`, true)?.uuid).toBe('u-1')
    expect(newestMainLine(`${line()}\n${whole}`, true)?.uuid).toBe('u-1') // no newline after it: still being written
    expect(newestMainLine(`${line()}\n${whole}\n`, true)?.uuid).toBe('whole')
    expect(newestMainLine(`${line()}\n${bookkeeping.join('\n')}\n${whole}`, true)?.uuid).toBe('u-1') // behind bookkeeping lines too: a whole line with no newline after it
  })
  test("the chunk's first line is passed over unless the chunk starts the file", () => {
    const text = `${line()}\n${bookkeeping[0]}\n`
    expect(newestMainLine(text, false)).toBeNull()
    expect(newestMainLine(text, true)?.uuid).toBe('u-1')
  })
  test('a line whose JSON or timestamp does not parse is passed over; no uuid is null', () => {
    expect(newestMainLine(`${line()}\n{"type":"assistant","isSidechain":false,\n`, true)?.uuid).toBe('u-1')
    expect(newestMainLine(`${line()}\n${line({ uuid: 'bad', timestamp: 'yesterday' })}\n`, true)?.uuid).toBe('u-1')
    expect(newestMainLine(`${line({ uuid: undefined })}\n`, true)).toEqual({ uuid: null, at: T, cut: false })
  })
  test('a usage-limit line is a main line like any, marked `cut`', () => {
    const cut = line({ uuid: 'cut', isApiErrorMessage: true, apiError: 'usage_limit_reached', quotaLimits: { rateLimitType: 'seven_day', resetsAt: 1800000000 } })
    expect(newestMainLine(`${cut}\n${bookkeeping.join('\n')}\n`, true)).toEqual({ uuid: 'cut', at: T, cut: true })
  })
  test('none: null', () => {
    expect(newestMainLine('', true)).toBeNull()
    expect(newestMainLine(bookkeeping.join('\n') + '\n', true)).toBeNull()
  })
})

const RECORD: AskRecord = { progress: '/work/proj/docs/progress.md', session: ID, at: T, why: 'compacted', wake: 'The session was compacted ...' }

describe("the ask's record (openRecordOf, isOwed)", () => {
  test('an open record of this session is read as written', () => {
    expect(openRecordOf(JSON.stringify(RECORD), ID)).toEqual(RECORD)
    for (const why of ['other-compaction', 'did-not-run'] as const) expect(openRecordOf(JSON.stringify({ ...RECORD, why }), ID)?.why).toBe(why)
  })
  test("a settled record, another session's, or one in another form is none", () => {
    expect(openRecordOf(JSON.stringify({ ...RECORD, settled: T + 1 }), ID)).toBeNull()
    expect(openRecordOf(JSON.stringify(RECORD), 'bbbbbbbb-5555-6666-7777-888888888888')).toBeNull()
    for (const over of [{ at: '1' }, { why: 'other' }, { wake: null }, { progress: 1 }, { session: undefined }]) expect(openRecordOf(JSON.stringify({ ...RECORD, ...over }), ID)).toBeNull()
    for (const text of ['', 'null', '[]', 'not json']) expect(openRecordOf(text, ID)).toBeNull()
  })
  const main = (at: number): MainLine => ({ uuid: 'x', at, cut: false })
  test('owed while no main-thread assistant line is at or after its time', () => {
    expect(isOwed(RECORD, null)).toBe(true)
    expect(isOwed(RECORD, main(T - 1))).toBe(true)
    expect(isOwed(RECORD, main(T))).toBe(false)
    expect(isOwed(RECORD, main(T + 5 * SEC))).toBe(false)
  })
  test('no record, or a settled one, is not owed', () => {
    expect(isOwed(null, null)).toBe(false)
    expect(isOwed({ ...RECORD, settled: T }, null)).toBe(false)
  })
})

// A usage-limit line as the main line: `cut`, a yes or no. The line's keys and value types are those seen on 2.1.337; texts,
// ids and times are made up.
const CUT_RESET = 1_800_000_000 // epoch seconds
const cutLine = (over: Record<string, unknown> = {}, quota: Record<string, unknown> = {}) =>
  line({
    uuid: 'cut',
    requestId: 'req_x',
    message: { id: 'm', container: null, model: '<synthetic>', role: 'assistant', stop_reason: 'stop_sequence', stop_sequence: '', type: 'message', usage: { input_tokens: 0, output_tokens: 0 }, content: [{ type: 'text', text: 'the weekly limit is used up' }] },
    apiError: 'usage_limit_reached',
    apiErrorParams: { rate_limit_info: { status: 'rejected', resetsAt: CUT_RESET, rateLimitType: 'seven_day' }, plan_limit_line: 'the weekly limit is used up' },
    quotaLimits: { status: 'rejected', resetsAt: CUT_RESET, rateLimitType: 'seven_day', ...quota },
    error: 'rate_limit',
    isApiErrorMessage: true,
    apiErrorStatus: 429,
    apiErrorType: 'rate_limit_error',
    ...over,
  })
const queueOp = (operation: string, content?: string) => JSON.stringify({ type: 'queue-operation', operation, timestamp: '2026-01-02T03:50:05.000Z', sessionId: ID, ...(content === undefined ? {} : { content }) })
const NOTE = '<task-notification>\n<task-id>b1</task-id>\n<status>completed</status>\n</task-notification>'
/** Whether the piece that holds just this line has a cut-off as its newest main line. */
const cutOf = (text: string) => newestMainLine(`${text}\n`, true)?.cut

describe("a line that records a request refused at a usage limit (newestMainLine's `cut`, strict)", () => {
  test('it is one whatever limit it names and whenever that resets', () => {
    for (const quota of [{}, { rateLimitType: 'five_hour', resetsAt: 1_799_900_000 }, { rateLimitType: 'a_limit_of_another_kind' }, { rateLimitType: undefined, resetsAt: undefined }])
      expect(cutOf(cutLine({}, quota))).toBe(true)
  })
  test("a transient 429's line is none (the same error, no apiError or quotaLimits: a live probe), nor a credits refusal (billing_error)", () => {
    const transient = line({ isApiErrorMessage: true, error: 'rate_limit', apiErrorStatus: 429, message: { role: 'assistant', content: [{ type: 'text', text: 'the server asks to slow down' }] } })
    const credits = line({ isApiErrorMessage: true, error: 'billing_error', apiErrorStatus: 400, resendCannotCure: true, message: { role: 'assistant', content: [{ type: 'text', text: 'no credit is left' }] } })
    expect([cutOf(transient), cutOf(credits)]).toEqual([false, false])
  })
  test('a line with quotaLimits but another apiError is none, and so is one with quotaLimits and no apiError', () => {
    expect([cutOf(cutLine({ apiError: 'max_output_tokens' })), cutOf(cutLine({ apiError: undefined }))]).toEqual([false, false])
  })
  test('quotaLimits that is no object is none', () => {
    for (const quotaLimits of ['seven_day', null, [], undefined]) expect(cutOf(cutLine({ quotaLimits }))).toBe(false)
  })
  test('a sidechain cut-off is passed over (a subagent cut off), and so is one with no isSidechain or another type: the main line before it is the newest', () => {
    for (const over of [{ isSidechain: true }, { isSidechain: undefined }, { type: 'user' }])
      expect(newestMainLine([line({ uuid: 'main' }), cutLine(over)].join('\n') + '\n', true)).toEqual({ uuid: 'main', at: T, cut: false })
  })
})

describe("the cut-off as the transcript's newest main line (newestMainLine)", () => {
  test('the cut-off line, read back past the lines that follow it (a queue operation, bookkeeping), is marked', () => {
    const text = [line({ uuid: 'before' }), cutLine(), queueOp('enqueue', 'QUEUED-ONE'), ...bookkeeping.slice(3)].join('\n') + '\n'
    expect(newestMainLine(text, true)).toEqual({ uuid: 'cut', at: T, cut: true })
  })
  test('a dequeued task notification after the cut-off changes nothing: no request ran, the cut-off stands', () => {
    const user = JSON.stringify({ type: 'user', isSidechain: false, timestamp: '2026-01-02T03:50:06.000Z', message: { role: 'user', content: NOTE } })
    const text = [cutLine(), queueOp('enqueue', NOTE), queueOp('dequeue'), user, JSON.stringify({ type: 'system', isSidechain: false, subtype: 'x' })].join('\n') + '\n'
    expect(newestMainLine(text, true)?.cut).toBe(true)
  })
  test('a request answered after it ends it, and so does a second cut-off line, which is the one that counts', () => {
    expect(newestMainLine([cutLine(), line({ uuid: 'answer', timestamp: '2026-01-02T04:00:00.000Z' })].join('\n') + '\n', true)).toEqual({ uuid: 'answer', at: Date.parse('2026-01-02T04:00:00.000Z'), cut: false })
    const second = cutLine({ uuid: 'cut2' }, { rateLimitType: 'five_hour', resetsAt: 1_799_900_000 })
    expect(newestMainLine([cutLine(), queueOp('enqueue', 'old'), second].join('\n') + '\n', true)).toMatchObject({ uuid: 'cut2', cut: true })
  })
})
