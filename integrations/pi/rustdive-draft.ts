import { execFile } from "node:child_process";
import { isAbsolute } from "node:path";
import type { ExtensionAPI, ExtensionCommandContext } from "@earendil-works/pi-coding-agent";

const CONTEXT_BYTES = 48 * 1024;
const INSTRUCTION_BYTES = 2048;
const DRAFT_BYTES = 4096;
const TIMEOUT_MS = 15_000;

function completedOutput(ctx: ExtensionCommandContext) {
  const branch = ctx.sessionManager.getBranch();
  for (let i = branch.length - 1; i >= 0; i--) {
    const entry = branch[i];
    if (entry.type !== "message") continue;
    const message = entry.message;
    if (message.role !== "assistant" || message.stopReason !== "stop") return;
    // Only rendered assistant text from this turn. Never include hidden thinking,
    // earlier user messages, provider metadata, tool output or other panes.
    const text = message.content.filter((part) => part.type === "text").map((part) => part.text).join("\n");
    if (text.trim() && Buffer.byteLength(text, "utf8") <= CONTEXT_BYTES) return { id: entry.id, text };
    return;
  }
}

function localRunner() {
  const exe = process.env.RUSTDIVE_PI_EXE;
  const model = process.env.RUSTDIVE_PI_MODEL;
  const address = process.env.RUSTDIVE_PI_ENDPOINT;
  if (!exe || !isAbsolute(exe) || !model || !model.trim() || !address) return;
  let endpoint: URL;
  try { endpoint = new URL(address); } catch { return; }
  if (endpoint.protocol !== "http:" || endpoint.hostname !== "127.0.0.1" || !endpoint.port ||
    endpoint.username || endpoint.password || endpoint.search || endpoint.hash || endpoint.pathname !== "/v1") return;
  return { exe, model, endpoint: endpoint.href };
}

function literalDraft(runner: NonNullable<ReturnType<typeof localRunner>>, context: string, instruction: string, signal: AbortSignal) {
  const childEnv = Object.fromEntries(Object.entries(process.env).filter(([key]) =>
    /^(path|systemroot|windir|home|userprofile|appdata|localappdata|temp|tmp)$/i.test(key)));
  return new Promise<string>((resolve, reject) => {
    const child = execFile(runner.exe, ["--log", "off", "draft", "--provider", "loopback", "--endpoint", runner.endpoint,
      "--model", runner.model, "--context-stdin", `--instruction=${instruction}`, "--for-staging", "--json"],
    { env: { ...childEnv, RUST_LOG: "off" }, shell: false, windowsHide: true, signal, timeout: TIMEOUT_MS, maxBuffer: 32768 },
    (error, stdout) => {
      if (error) { reject(new Error("Local RustDive draft failed")); return; }
      try {
        const reply = JSON.parse(stdout);
        const text = reply.draft;
        if (reply.submitted !== false || reply.staging_eligible !== true || typeof text !== "string" ||
          !text.trim() || text.length > DRAFT_BYTES || /[^\x20-\x7e]/.test(text)) throw new Error("Invalid draft");
        resolve(text);
      } catch { reject(new Error("Unusable literal RustDive draft")); }
    });
    child.stdin?.on("error", () => { /* The process callback owns error reporting. */ });
    child.stdin?.end(context, "utf8");
  });
}

export default function rustdiveDraft(pi: ExtensionAPI) {
  let active: AbortController | undefined;
  const invalidate = () => { active?.abort(); };
  pi.on("agent_start", invalidate);
  pi.on("session_before_switch", invalidate);
  pi.on("session_before_fork", invalidate);
  pi.on("session_before_compact", invalidate);
  pi.on("session_before_tree", invalidate);
  pi.on("session_shutdown", invalidate);
  pi.registerCommand("rustdive-draft", {
    description: "Use the latest Pi reply to prepare an unsent RustDive draft",
    handler: async (args, ctx) => {
      if (!ctx.hasUI || !process.stdin.isTTY || !process.stdout.isTTY) return;
      if (active || !ctx.isIdle() || ctx.ui.getEditorText() !== "" || ctx.ui.getEditorComponent()) {
        ctx.ui.notify("RustDive needs an empty, idle, standard Pi editor.", "warning");
        return;
      }
      const instruction = args.trim();
      const output = completedOutput(ctx);
      const runner = localRunner();
      if (!instruction || Buffer.byteLength(instruction, "utf8") > INSTRUCTION_BYTES || /[\x00-\x1f\x7f]/.test(instruction) || !output || !runner) {
        ctx.ui.notify("RustDive needs a completed Pi reply, a one-line instruction and an explicit loopback composer.", "warning");
        return;
      }
      const controller = new AbortController();
      active = controller;
      const session = ctx.sessionManager.getSessionId();
      const leaf = ctx.sessionManager.getLeafId();
      const unchanged = () => !controller.signal.aborted && ctx.isIdle() && ctx.sessionManager.getSessionId() === session &&
        ctx.sessionManager.getLeafId() === leaf && completedOutput(ctx)?.id === output.id &&
        ctx.ui.getEditorText() === "" && !ctx.ui.getEditorComponent();
      try {
        // Never intercept, inspect or retain keys. Let all terminal input continue
        // to Pi and cancel pending composition when the operator resumes typing.
        const removeListener = ctx.ui.onTerminalInput(invalidate);
        let draft: string;
        try {
          draft = await literalDraft(runner, output.text, instruction, controller.signal);
        } finally {
          removeListener();
        }
        if (!unchanged()) { ctx.ui.notify("RustDive discarded a stale draft.", "warning"); return; }
        const choice = await ctx.ui.select(`RustDive draft (not sent): ${draft}`, ["Keep editor empty", "Stage in Pi editor"], { signal: controller.signal, timeout: 60_000 });
        if (choice !== "Stage in Pi editor" || !unchanged()) return;
        // This is an editor setter, not a key event, prompt call, paste or submission.
        ctx.ui.setEditorText(draft);
        if (ctx.ui.getEditorText() === draft) ctx.ui.notify("RustDive draft staged; not submitted.", "info");
        else ctx.ui.notify("Pi did not confirm the staged text.", "warning");
      } catch {
        if (!controller.signal.aborted) ctx.ui.notify("Local RustDive did not return a valid unsent draft.", "warning");
      } finally {
        if (active === controller) active = undefined;
      }
    },
  });
}
