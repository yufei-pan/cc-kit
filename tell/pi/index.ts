/**
 * tell's inbox in pi: what `tell NAME 'TEXT'` leaves in ~/.local/state/tell/NAME comes into this session as messages, and after
 * a compaction the agent is told to read its progress file. Load it for one session alone, by name:
 *
 *     TELL_NAME=pilot pi -e .../tell/pi/index.ts
 *
 * No message is lost: pi holds a message that was handed to it in memory alone at first, and Esc, a quit or a crash clears it.
 * So a file goes only once the session holds its message on disk, when the first step of the answer (a reply and its tool calls)
 * is over, and is offered again until then. When pi died in that step, the message comes a second time: nobody would answer the
 * first. Killed later, the message is in the session, unanswered until the next message or prompt: offering it again could do the
 * work twice.
 */
import * as fs from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";

type Details = { file: string; pid: number };
const COMPACTED =
	"A compaction just ran. Before any other work, read your progress file whole; never rebuild the list of open work from the summary.";

export default function (pi: ExtensionAPI) {
	const name = process.env.TELL_NAME ?? "";
	if (!name || name.startsWith(".") || name.includes("/")) {
		throw new Error("tell: TELL_NAME must hold this session's name, e.g. TELL_NAME=pilot");
	}
	const dir = join(homedir(), ".local/state/tell", name);
	let clock: ReturnType<typeof setInterval> | undefined;

	/** The messages that wait, oldest first. A file goes once the session holds the message that this process made of it. */
	const waiting = (ctx: ExtensionContext) => {
		const files = fs.existsSync(dir) ? fs.readdirSync(dir).filter((file) => !file.startsWith(".")).sort() : [];
		if (!files.length) return [];
		const held = ctx.sessionManager.getEntries().flatMap((e) => (e.type === "custom_message" && e.customType === "tell" ? [e.details as Details] : []));
		return files.flatMap((file) => {
			try {
				if (!held.some((d) => d.file === file && d.pid === process.pid)) {
					return [{ customType: "tell", content: fs.readFileSync(join(dir, file), "utf8"), display: true, details: { file, pid: process.pid } }];
				}
				fs.unlinkSync(join(dir, file));
			} catch {} // another process took it, or it is no message
			return [];
		});
	};

	pi.on("session_start", (_event, ctx) => {
		fs.mkdirSync(dir, { recursive: true, mode: 0o700 });
		// Idle, the oldest starts a turn, whose end takes in the others. A look a second, and no watch on the folder: it also
		// finds what came during a compaction, what an Esc left, and what was there before the start. A custom message, never a
		// user's: the guard takes a user's message for the user's own word.
		clock = setInterval(() => {
			try {
				const [oldest] = ctx.isIdle() ? waiting(ctx) : [];
				if (oldest) pi.sendMessage(oldest, { triggerTurn: true });
			} catch {} // an error thrown in a timer would end pi
		}, 1000);
	});
	pi.on("session_shutdown", () => clearInterval(clock));

	// At work, they come in after the running tool calls, straight into the session file. A step that ended in an error or an Esc
	// takes none: pi then makes no further request, or only retries. They wait for the clock.
	pi.on("turn_end", (event, ctx) => {
		const messages = event.outcome === "completed" && !ctx.signal?.aborted ? waiting(ctx) : [];
		if (!messages.length) return;
		return { entries: [...event.entries, ...messages.map((m) => ({ type: "custom_message" as const, ...m }))], continue: true };
	});

	pi.on("session_compact", () => {
		pi.sendMessage({ customType: "tell-compacted", content: COMPACTED, display: true }, { triggerTurn: true });
	});
}
