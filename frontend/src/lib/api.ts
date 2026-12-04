/**
 * Typed REST client = openapi-fetch + types generated from FastAPI's OpenAPI (scripts/gen_protocol.py).
 * Library-first (ADR-0028): no hand-written request plumbing or response types.
 * `/api/*` is proxied to FastAPI by next.config.ts (same-origin); WebSockets go direct (WS_URL).
 */
import createClient from "openapi-fetch";

import type { components, paths } from "@/lib/generated/api";
import type { SearchView, ServerMessage } from "@/lib/protocol";

export const WS_URL = process.env.NEXT_PUBLIC_WS_URL ?? "ws://127.0.0.1:8010";

export const api = createClient<paths>({ baseUrl: "" });

export type Catalog = components["schemas"]["CatalogOut"];
export type VehicleDetail = components["schemas"]["VehicleDetailOut"];
export type CreatedSession = components["schemas"]["SessionCreated"];

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
  ) {
    super(message);
  }
}

/** FastAPI errors are {detail: {code, message}} or {detail: "text"}. */
function toError(status: number, error: unknown): ApiError {
  const d = (error as { detail?: unknown } | undefined)?.detail ?? error;
  if (d && typeof d === "object" && "message" in d) {
    const o = d as { code?: string; message: string };
    return new ApiError(status, o.code ?? "error", o.message);
  }
  return new ApiError(status, "error", typeof d === "string" ? d : "Something went wrong");
}

/** Drops "no filter" values: the API's parameter names are the filter fields, so nothing is mapped. */
function set<T extends object>(o: T): { [K in keyof T]?: NonNullable<T[K]> } {
  const on = ([, v]: [string, unknown]) => v !== null && v !== false && !(Array.isArray(v) && v.length === 0);
  return Object.fromEntries(Object.entries(o).filter(on)) as { [K in keyof T]?: NonNullable<T[K]> };
}

export async function fetchVehicles({ filters, query, sort }: SearchView): Promise<Catalog> {
  const { data, error, response } = await api.GET("/api/vehicles", {
    params: { query: { ...set(filters), query: query ?? undefined, sort, limit: 48 } },
  });
  if (!data) throw toError(response.status, error);
  return data;
}

export async function fetchMakes(): Promise<string[]> {
  const { data, error, response } = await api.GET("/api/vehicles/facets");
  if (!data) throw toError(response.status, error);
  return data.makes;
}

export async function fetchVehicle(id: string): Promise<VehicleDetail> {
  const { data, error, response } = await api.GET("/api/vehicles/{short_id}", { params: { path: { short_id: id } } });
  if (!data) throw toError(response.status, error);
  return data;
}

/** Step 1 of a voice session: caps + signed token. The call itself is made by the OpenAI WebRTC transport. */
export async function prepareSession(
  mode: "voice" | "text" = "voice",
  resume?: { id: string; token: string },
  search?: SearchView,
  passcode?: string,
): Promise<CreatedSession> {
  const { data, error, response } = await api.POST("/api/session", {
    body: { mode, resume_from: resume?.id ?? null, resume_token: resume?.token ?? null, passcode: passcode ?? null, search: search ?? null },
  });
  if (!data) throw toError(response.status, error);
  return data;
}


type SessionState = { live: boolean; resumable: boolean; snapshot: ServerMessage };
export async function getSessionState(id: string, token: string): Promise<SessionState> {
  const { data, error, response } = await api.GET("/api/session/{session_id}/state", {
    params: { path: { session_id: id }, header: { "x-session-token": token } },
  });
  if (!data) throw toError(response.status, error);
  return data as unknown as SessionState;
}

export async function warmApi(): Promise<void> {
  await api.POST("/api/warm");
}

export async function endSessionApi(id: string, token: string): Promise<void> {
  await api.POST("/api/session/{session_id}/end", {
    params: { path: { session_id: id }, header: { "x-session-token": token } },
  });
}

export async function sendText(id: string, token: string, text: string, messageId: string): Promise<string | null> {
  const { data, error, response } = await api.POST("/api/session/{session_id}/text", {
    params: { path: { session_id: id }, header: { "x-session-token": token } },
    body: { text, message_id: messageId },
  });
  if (!data) throw toError(response.status, error);
  return data.reply ?? null;
}

export interface LeadInput {
  kind: "reserve" | "callback" | "handoff";
  vehicle_id?: string;
  name: string;
  phone: string;
  preferred_time?: string;
  consent: boolean;
}
export async function postLead(id: string, token: string, lead: LeadInput): Promise<void> {
  const { error, response } = await api.POST("/api/session/{session_id}/lead", {
    params: { path: { session_id: id }, header: { "x-session-token": token } },
    body: { ...lead, vehicle_id: lead.vehicle_id ?? null, preferred_time: lead.preferred_time ?? null },
  });
  if (!response.ok) throw toError(response.status, error);
}

export const money = (n: number) => `£${n.toLocaleString("en-GB")}`;
export const miles = (n: number) => `${n.toLocaleString("en-GB")} mi`;
