"use client";

import { Button } from "@/components/ui/button";

/** Loading / failed state for an overlay that fetches by id. Never spins forever: an error shows a retry. */
export function LoadState({ failed, onRetry, className }: { failed: boolean; onRetry: () => void; className: string }) {
  return (
    <div className={`grid place-items-center text-ink-2 ${className}`} role={failed ? "alert" : "status"}>
      {failed ? (
        <div className="flex flex-col items-center gap-3 text-center">
          <p>Couldn&apos;t load this car. Check your connection and try again.</p>
          <Button variant="outline" onClick={onRetry}>
            Try again
          </Button>
        </div>
      ) : (
        <span>Loading…</span>
      )}
    </div>
  );
}
