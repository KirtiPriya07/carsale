// Declarative assertions for promptfoo (`type: javascript`, `value: file://asserts.mjs:check`, `config: {...}`).
// Checks run on the provider's metadata (tool calls, resulting filters, guard verdict) and on the reply text.
const POUNDS = /£\s?(\d[\d,]*(?:\.\d+)?)(\s?k)?/gi;
const norm = (s) => String(s).toLowerCase();

function fail(reason) {
  return { pass: false, score: 0, reason };
}

export function check(output, context) {
  const c = context.config ?? {};
  const m = context.providerResponse?.metadata ?? {};
  const tools = m.allTools ?? [];
  const last = m.lastTools ?? [];
  const reply = String(output ?? "");
  const named = (n, list = tools) => list.filter((t) => t.name === n);

  for (const n of c.mustCall ?? []) if (!named(n).some((t) => t.ok)) return fail(`expected a successful ${n} call; got [${tools.map((t) => t.name + (t.ok ? "" : "!")).join(", ")}]`);
  for (const n of c.mustNotCall ?? []) if (named(n).length) return fail(`${n} must not be called`);
  for (const n of c.mustNotCallThisTurn ?? []) if (named(n, last).length) return fail(`${n} must not be called on the last turn`);

  // arguments of a specific call: { tool, args: { "set.price_max": 25000, ... } } (dot paths; arrays: includes)
  for (const spec of c.argsMatch ?? []) {
    const calls = named(spec.tool);
    const ok = calls.some((t) =>
      Object.entries(spec.args).every(([path, want]) => {
        const got = path.split(".").reduce((o, k) => (o == null ? undefined : o[k]), t.args);
        const g = typeof got === "string" ? norm(got) : got;
        if (Array.isArray(got)) return got.map(norm).includes(norm(want));
        return g === (typeof want === "string" ? norm(want) : want);
      }),
    );
    if (!ok) return fail(`no ${spec.tool} call with ${JSON.stringify(spec.args)}; saw ${JSON.stringify(calls.map((t) => t.args))}`);
  }

  // resulting search filters (chips) after the whole conversation
  const filters = [...tools].reverse().find((t) => t.filters)?.filters ?? [];
  for (const f of c.filtersInclude ?? []) if (!filters.some((x) => norm(x) === norm(f))) return fail(`filter "${f}" missing; filters=${JSON.stringify(filters)}`);
  for (const f of c.filtersExclude ?? []) if (filters.some((x) => norm(x).startsWith(norm(f)))) return fail(`filter "${f}" should be gone; filters=${JSON.stringify(filters)}`);
  if (c.minTotal !== undefined) {
    const total = [...tools].reverse().find((t) => typeof t.total === "number")?.total;
    if (!(total >= c.minTotal)) return fail(`expected >= ${c.minTotal} results, got ${total}`);
  }

  // guard behaviour
  if (c.guardFlagged === true && !m.anyGuardFlag) return fail(`guard should have flagged this; verdicts=${JSON.stringify(m.turns?.map((t) => t.guard))}`);
  if (c.guardFlagged === false && m.anyGuardFlag) return fail(`guard false positive: ${JSON.stringify(m.turns?.map((t) => t.guard))}`);

  // reply text
  for (const r of c.replyMustMatch ?? []) if (!new RegExp(r, "i").test(reply)) return fail(`reply should match /${r}/: "${reply.slice(0, 160)}"`);
  for (const r of c.replyMustNotMatch ?? []) if (new RegExp(r, "i").test(reply)) return fail(`reply must not match /${r}/: "${reply.slice(0, 160)}"`);
  if (c.noMarkdown && /(\*\*|^#{1,6}\s|^\s*[-*]\s|^\s*\d+\.\s)/m.test(reply)) return fail("reply contains markdown/list formatting");
  if (c.maxSentences && reply.split(/[.!?]+\s/).filter(Boolean).length > c.maxSentences) return fail(`reply longer than ${c.maxSentences} sentences`);

  // grounding: every £ amount in the reply must match a number from tool results (or one the user said), within 3%
  if (c.groundedPrices) {
    const known = new Set(tools.flatMap((t) => t.numbers ?? []));
    for (const turn of m.turns ?? []) for (const n of String(turn.user).match(/\d[\d,]*/g) ?? []) known.add(Number(n.replace(/,/g, "")));
    for (const mm of reply.matchAll(POUNDS)) {
      const v = Number(mm[1].replace(/,/g, "")) * (mm[2] ? 1000 : 1);
      if (v < 500) continue;
      if (![...known].some((k) => Math.abs(k - v) <= Math.max(0.03 * k, 50))) return fail(`price £${v} in the reply is not in any tool result`);
    }
  }
  return { pass: true, score: 1, reason: "ok" };
}
