import type { NextConfig } from "next";

/**
 * Frontend-only Next.js (ADR-0027): no API routes, no server actions, no secrets.
 * `/api/*` is proxied to FastAPI so REST and cookies are same-origin. WebSockets cannot be proxied by Vercel
 * rewrites, so the browser connects to NEXT_PUBLIC_WS_URL directly (token + Origin checked server-side).
 */
const BACKEND_URL = process.env.BACKEND_URL ?? "http://127.0.0.1:8010"; // 127.0.0.1: `localhost` hits IPv6 first

const PRODUCTION = process.env.NODE_ENV === "production";
const WS_ORIGIN = process.env.NEXT_PUBLIC_WS_URL ?? "ws://127.0.0.1:8010";
const sentryOrigin = process.env.NEXT_PUBLIC_SENTRY_DSN ? new URL(process.env.NEXT_PUBLIC_SENTRY_DSN).origin : "";

// WebRTC media is not governed by connect-src; the SDP exchange goes to our own origin.
const CSP = [
  "default-src 'self'",
  "script-src 'self' 'unsafe-inline'", // Next.js inline bootstrap; nonces would disable static rendering
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data: blob: https:",
  "media-src 'self' blob:",
  "font-src 'self' data:",
  `connect-src 'self' ${WS_ORIGIN} ${sentryOrigin}`.trim(),
  "frame-ancestors 'none'",
  "base-uri 'self'",
  "form-action 'self'",
].join("; ");

const nextConfig: NextConfig = {
  cacheComponents: true,
  partialPrefetching: true,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
  async headers() {
    if (!PRODUCTION) return []; // the dev server needs eval and its own websocket
    return [
      {
        source: "/:path*",
        headers: [
          { key: "Content-Security-Policy", value: CSP },
          { key: "Strict-Transport-Security", value: "max-age=31536000; includeSubDomains" },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "no-referrer" },
          { key: "Permissions-Policy", value: "microphone=(self), camera=(), geolocation=()" },
        ],
      },
    ];
  },
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${BACKEND_URL}/api/:path*` }];
  },
  images: { unoptimized: true }, // images are pre-sized WebP in /public/vehicles
};

export default nextConfig;
