/**
 * Polling that slows down on a slow server: the next refresh waits at least `minMs`, and at least twice
 * as long as the last request took, so a small free instance is never asked for more than it can answer.
 */
export function makePacer(minMs: number) {
  let last = 0;
  return {
    async time<T>(f: () => Promise<T>): Promise<T> {
      const t = performance.now();
      try {
        return await f();
      } finally {
        last = performance.now() - t;
      }
    },
    interval(): number {
      return Math.max(minMs, Math.round(2 * last));
    },
  };
}
