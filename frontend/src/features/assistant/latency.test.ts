import { describe, expect, it } from "vitest";

import { Stopwatches } from "./latency";

describe("stopwatches", () => {
  it("reports each running metric once", () => {
    const seen: [string, number][] = [];
    let t = 0;
    const w = new Stopwatches((m, ms) => seen.push([m, ms]), () => t);
    w.stop("ttfa");
    w.start("ttfa", "speech_to_results");
    t = 750;
    w.stop("ttfa");
    w.stop("ttfa");
    w.cancel("speech_to_results");
    w.stop("speech_to_results");
    expect(seen).toEqual([["ttfa", 750]]);
  });
});
