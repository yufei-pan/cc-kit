// The test world's side of the seam in hooks/machine.ts: it adds no field to the world and answers nothing, so register-world.ts answers as the
// engine meets the mod as shipped. A file laid over hooks/machine.ts may need one laid over this too, and it is no more stable an interface.
import type { World } from './register-world'

export type ExtWorld = Record<never, never>

export const extDefaults = (): ExtWorld => ({})

export async function extRun(_w: World, _e: { argv: readonly string[]; init?: { timeoutMs?: number } }, _t: unknown): Promise<undefined> {
  return undefined
}

export function extExists(_w: World, _path: string, _count: (name: string) => void): undefined {
  return undefined
}

export async function extRead(_w: World, _path: string, _count: (name: string) => void, _clock: unknown): Promise<undefined> {
  return undefined
}

export function extWrite(_w: World, _path: string, _count: (name: string) => void): void {}

/** Whether a tick with no ask owed reads the transcript's tail (hooks/machine.ts, onTickNoAsk): here nothing would read what it finds, so it doesn't. */
export const readsWithNoAsk = false
