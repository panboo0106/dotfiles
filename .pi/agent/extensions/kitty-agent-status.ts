// Emits Kitty 0.51+ native OSC 7501 program_status reports directly to the
// terminal so Pi shares the exact same tab bar status icons as Antigravity CLI.
// No-ops outside Kitty or inside Herdr (herdr-agent-state.ts owns Herdr).
// @ts-nocheck

const IN_KITTY =
  Boolean(process.env.KITTY_WINDOW_ID) &&
  process.env.TERM_PROGRAM !== "herdr" &&
  process.env.HERDR_ENV !== "1";

function writeOsc7501(body: string): void {
  if (!IN_KITTY || !process.stdout.isTTY) {
    return;
  }
  try {
    process.stdout.write(`\x1b]7501;${body}\x1b\\`);
  } catch {
    // Ignore write failures on closing streams.
  }
}

export default function (pi) {
  if (!IN_KITTY) {
    return;
  }

  let rootSession = false;
  let agentActive = false;
  let blockedCount = 0;
  let blockedKind: "permission" | "question" = "question";
  let lastPayload = "";

  function emit(body: string, force = false): void {
    if (!force && body === lastPayload) {
      return;
    }
    lastPayload = body;
    writeOsc7501(body);
  }

  function syncActiveState(): void {
    if (!rootSession) return;
    if (blockedCount > 0) {
      emit(`id=pi:state=blocked:kind=${blockedKind}:app=pi`);
    } else if (agentActive) {
      emit("id=pi:state=working:app=pi");
    } else {
      emit("id=pi:state=idle:app=pi");
    }
  }

  function pushBlocked(kind: "permission" | "question"): void {
    if (!rootSession) return;
    blockedCount += 1;
    blockedKind = kind;
    syncActiveState();
  }

  function popBlocked(): void {
    if (!rootSession) return;
    blockedCount = Math.max(0, blockedCount - 1);
    syncActiveState();
  }

  pi.events.on("herdr:blocked", (data) => {
    if (!rootSession) return;
    if (data?.active) {
      pushBlocked("question");
    } else {
      popBlocked();
    }
  });

  pi.on("session_start", (_event, ctx) => {
    // TUI only: skip headless/RPC/subagent sessions.
    if (ctx?.mode !== "tui") {
      return;
    }
    rootSession = true;
    blockedCount = 0;
    agentActive = ctx?.isIdle?.() === false;
    emit(
      agentActive ? "id=pi:state=working:app=pi" : "id=pi:state=idle:app=pi",
      true
    );
  });

  pi.on("agent_start", () => {
    if (!rootSession) return;
    agentActive = true;
    blockedCount = 0;
    emit("id=pi:state=working:app=pi");
  });

  pi.on("tool_approval_requested", () => pushBlocked("permission"));
  pi.on("tool_approval_resolved", () => popBlocked());
  pi.on("plan_review_requested", () => pushBlocked("question"));
  pi.on("plan_review_resolved", () => popBlocked());
  pi.on("ui_prompt_start", () => pushBlocked("question"));
  pi.on("ui_prompt_end", () => popBlocked());

  pi.on("agent_settled", (_event, ctx) => {
    if (!rootSession || ctx?.isIdle?.() !== true) return;
    agentActive = false;
    blockedCount = 0;
    // Kitty natively tracks `done` as unseen when unfocused and clears it on focus.
    emit("id=pi:state=done:app=pi", true);
  });

  pi.on("session_shutdown", () => {
    if (!rootSession) return;
    rootSession = false;
    agentActive = false;
    blockedCount = 0;
    emit("id=pi:state=clear", true);
  });
}
