/**
 * Runtime validation of every WebSocket message (CLAUDE.md rule). Validators are built from the SAME JSON Schema
 * that generated the TS types, so server, types and validators cannot drift (ADR-0017).
 */
import { z } from "zod";

import serverSchema from "./generated/ServerMessage.schema.json";
import type { ServerMessage } from "./generated/ServerMessage";

export type { ServerMessage } from "./generated/ServerMessage";
export type { ClientMessage } from "./generated/ClientMessage";

/** Inbound validation tolerates fields this build does not know yet: an additive server change must not silence the
 * screen. Required fields, types, the version, `kind` and the payload type stay strict. */
function tolerant(node: unknown): unknown {
  if (Array.isArray(node)) return node.map(tolerant);
  if (node === null || typeof node !== "object") return node;
  return Object.fromEntries(
    Object.entries(node)
      .filter(([k, v]) => !(k === "additionalProperties" && v === false))
      .map(([k, v]) => [k, tolerant(v)]),
  );
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
const serverValidator = z.fromJSONSchema(tolerant(serverSchema) as any);

export type Parsed = { ok: true; message: ServerMessage } | { ok: false; seq: number | null; reason: string };

export function parseServerMessage(raw: string): Parsed {
  try {
    const json: unknown = JSON.parse(raw);
    const parsed = serverValidator.safeParse(json);
    if (parsed.success) return { ok: true, message: json as ServerMessage };
    const seq = (json as { seq?: unknown } | null)?.seq;
    const issue = parsed.error.issues[0];
    return { ok: false, seq: typeof seq === "number" ? seq : null, reason: `${issue?.path.join(".")}: ${issue?.message}`.slice(0, 200) };
  } catch {
    return { ok: false, seq: null, reason: "not JSON" };
  }
}

export type { VehicleCard, SearchView, Filters, DiffRow, ScreenState, FinanceExample } from "./generated/ServerMessage";
