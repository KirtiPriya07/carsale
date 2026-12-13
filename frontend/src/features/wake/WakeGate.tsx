"use client";

/**
 * First visit of a browser session: the free API host sleeps when idle and takes 1-2 minutes to wake. Until it
 * answers, the storefront is not mounted (no "0 cars", no failed calls) and the buyer gets something to play with.
 * The flag is a session cookie: shared by every tab, gone when the browser closes.
 */
import { useQuery } from "@tanstack/react-query";
import { useEffect, useState, useSyncExternalStore } from "react";

import { api } from "@/lib/api";
import { WakeScreen } from "./WakeScreen";

const COOKIE = "ava_awake=1";
const RETRY_MS = 3_000;
const ATTEMPT_TIMEOUT_MS = 15_000;
const MIN_SHOW_MS = 1_800; // a server that is already awake must not make the screen flicker
const SLOW_AFTER_S = 150;

const noChange = () => () => {};
const seenBefore = () => document.cookie.split("; ").includes(COOKIE);

async function ping(signal: AbortSignal): Promise<true> {
  const { data } = await api.GET("/api/vehicles", {
    params: { query: { limit: 1 } },
    signal: AbortSignal.any([signal, AbortSignal.timeout(ATTEMPT_TIMEOUT_MS)]),
  });
  if (typeof data?.total !== "number") throw new Error("asleep"); // a host's "waking up" page is not an answer
  return true;
}

export function WakeGate({ children }: { children: React.ReactNode }) {
  // null on the server and while hydrating: the cookie can only be read in the browser
  const seen = useSyncExternalStore<boolean | null>(noChange, seenBefore, () => null);
  const [seconds, setSeconds] = useState(0);
  const [shownEnough, setShownEnough] = useState(false);
  const [skipped, setSkipped] = useState(false);
  const probe = useQuery({
    queryKey: ["wake"],
    queryFn: ({ signal }) => ping(signal),
    enabled: seen === false,
    retry: true,
    retryDelay: RETRY_MS,
    staleTime: Infinity,
  });
  const open = seen === true || skipped || (probe.isSuccess && shownEnough);

  useEffect(() => {
    if (probe.isSuccess) document.cookie = `${COOKIE}; path=/; SameSite=Lax`;
  }, [probe.isSuccess]);

  useEffect(() => {
    if (seen !== false || open) return;
    const clock = setInterval(() => setSeconds((s) => s + 1), 1000);
    const minimum = setTimeout(() => setShownEnough(true), MIN_SHOW_MS);
    return () => {
      clearInterval(clock);
      clearTimeout(minimum);
    };
  }, [seen, open]);

  if (open) return children;
  return <WakeScreen seconds={seconds} ready={probe.isSuccess} slow={seconds >= SLOW_AFTER_S} onSkip={() => setSkipped(true)} />;
}
