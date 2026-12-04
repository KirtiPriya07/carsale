/**
 * What the buyer actually waits for, measured in the browser (the audio never passes through the server).
 * One stopwatch per metric; stopping a stopwatch that is not running does nothing.
 */
export type Metric = "connect_session" | "connect_call" | "connect_greeting" | "ttfa" | "speech_to_results" | "reply_text";

export class Stopwatches {
  private running = new Map<Metric, number>();

  constructor(
    private report: (metric: Metric, ms: number) => void,
    private now: () => number = () => performance.now(),
  ) {}

  start(...metrics: Metric[]): void {
    for (const m of metrics) this.running.set(m, this.now());
  }

  /** `at`: when it really ended, if that was before it can be reported. */
  stop(metric: Metric, at?: number): void {
    const since = this.running.get(metric);
    if (since === undefined) return;
    this.running.delete(metric);
    this.report(metric, Math.round((at ?? this.now()) - since));
  }

  cancel(...metrics: Metric[]): void {
    for (const m of metrics) this.running.delete(m);
  }
}
