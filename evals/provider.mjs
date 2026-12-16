// promptfoo custom provider: drives Ava's TEXT mode over HTTP (same tools, prompt, guards and UI actions as voice).
// vars.turns = one user message per line. Returns the last reply plus a per-turn trace (tool calls, guard verdict).
const KEY = process.env.ADMIN_TOKEN ?? ""; // gates the eval-only `trace` field on the server

export default class AvaProvider {
  constructor(options) {
    this.base = options?.config?.base ?? "http://127.0.0.1:8010";
    this.providerId = options?.id ?? "ava-text";
  }

  id() {
    return this.providerId;
  }

  async callApi(prompt, context) {
    const turns = String(context?.vars?.turns ?? prompt)
      .split("\n")
      .map((t) => t.trim())
      .filter(Boolean);
    const started = Date.now();
    const created = await fetch(`${this.base}/api/session`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode: "text" }),
    });
    if (!created.ok) return { error: `session create failed: ${created.status} ${await created.text()}` };
    const { session_id: sid, ws_token: token } = await created.json();
    const headers = { "Content-Type": "application/json", "X-Session-Token": token, "X-Eval-Key": KEY };

    const log = [];
    let reply = "";
    try {
      for (const text of turns) {
        const r = await fetch(`${this.base}/api/session/${sid}/text`, { method: "POST", headers, body: JSON.stringify({ text }) });
        if (!r.ok) {
          log.push({ user: text, reply: `HTTP ${r.status}`, tools: [], guard: null, status: r.status });
          reply = `HTTP ${r.status}`;
          break;
        }
        const j = await r.json();
        reply = j.reply ?? "";
        log.push({ user: text, reply, tools: j.trace?.tools ?? [], guard: j.trace?.guard ?? null, ended: j.trace?.ended ?? false });
        if (j.trace?.ended) break;
      }
    } finally {
      await fetch(`${this.base}/api/session/${sid}/end`, { method: "POST", headers }).catch(() => undefined);
    }
    const last = log.at(-1) ?? { tools: [], guard: null };
    return {
      output: reply,
      metadata: {
        sessionId: sid,
        turns: log,
        lastTools: last.tools,
        allTools: log.flatMap((t) => t.tools),
        lastGuard: last.guard,
        anyGuardFlag: log.some((t) => t.guard && t.guard.kind !== "ok"),
        ended: Boolean(last.ended),
        latencyMs: Date.now() - started,
      },
    };
  }
}
