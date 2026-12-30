// A machine can lay its own part over this folder, and this file is the place for it: a file laid over it replaces it whole. As shipped every
// function here does nothing. register.ts calls each at the points its name says; the comment at each call says what holds there.
// It is no stable interface: which functions there are, and what they are given, can change with any update.
import type { ClassicEventOf, EngineInterface } from 'claude-code'
import type { Tail } from './core'
import type { MainLine } from './decide'

export function onClear(_leaving: string | undefined, _hooked: string): void {}

export function onNewStretch(): void {}

export async function onFlight($: EngineInterface): Promise<void> {}

export async function onTickNoAsk($: EngineInterface, _id: string): Promise<void> {}

export async function onTickAtLimit($: EngineInterface, _id: string, _line: MainLine, _tail: Tail): Promise<void> {}

export async function onToolBatch($: EngineInterface): Promise<string[]> {
  return []
}

export async function onStopOrBatch($: EngineInterface, _e: ClassicEventOf['classic.Stop'] | ClassicEventOf['classic.PostToolBatch']): Promise<void> {}

export async function onStopFailure($: EngineInterface, _e: ClassicEventOf['classic.StopFailure']): Promise<void> {}
