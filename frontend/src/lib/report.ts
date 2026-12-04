/**
 * Browser-side error reporting. Off unless NEXT_PUBLIC_SENTRY_DSN is set (a DSN is not a secret). The SDK is loaded
 * on first use. Never pass user text, transcripts or tokens in here.
 */
const DSN = process.env.NEXT_PUBLIC_SENTRY_DSN;

let sdk: Promise<typeof import("@sentry/browser")> | null = null;

function sentry() {
  sdk ??= import("@sentry/browser").then((s) => {
    s.init({ dsn: DSN });
    return s;
  });
  return sdk;
}

export function initReporting(): void {
  if (DSN) void sentry();
}

export function report(event: string, detail: string): void {
  console.warn(event, detail);
  if (DSN) void sentry().then((s) => s.captureMessage(`${event}: ${detail}`, "warning"));
}
