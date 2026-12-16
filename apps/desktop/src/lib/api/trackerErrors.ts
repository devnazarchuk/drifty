const TRACKER_DATABASE_UNAVAILABLE = "tracker_database_unavailable";
// The worker can still be preparing the database when the first retry runs.
export const TRACKER_DATABASE_READ_RETRY_DELAYS_MS = [15_000, 15_000] as const;

export function isTrackerDatabaseUnavailable(error: unknown): boolean {
  return error instanceof TrackerInvokeError && error.code === TRACKER_DATABASE_UNAVAILABLE;
}

export async function retryTrackerDatabaseRead<T>(read: () => Promise<T>, isCurrent: () => boolean): Promise<T> {
  for (const delayMs of TRACKER_DATABASE_READ_RETRY_DELAYS_MS) {
    try {
      return await read();
    } catch (error) {
      if (!isTrackerDatabaseUnavailable(error) || !isCurrent()) throw error;
      await new Promise<void>(resolve => window.setTimeout(resolve, delayMs));
      if (!isCurrent()) throw error;
    }
  }
  return read();
}

export type SubscribeToDatabaseRead = (listener: (startedAt: number) => void) => () => void;
const databaseReadListeners = new Set<(startedAt: number) => void>();

export const subscribeToTrackerDatabaseRead: SubscribeToDatabaseRead = (listener) => {
  databaseReadListeners.add(listener);
  return () => { databaseReadListeners.delete(listener); };
};

/** Only called for a native result from a guarded activity read. */
export function confirmTrackerDatabaseRead(startedAt: number): void {
  for (const listener of databaseReadListeners) listener(startedAt);
}

export class TrackerInvokeError extends Error {
  readonly code: typeof TRACKER_DATABASE_UNAVAILABLE | null;

  constructor(command: string, cause: unknown) {
    const message = cause instanceof Error ? cause.message : String(cause);
    super(`${command} failed: ${message}`);
    this.name = "TrackerInvokeError";
    this.code = cause === TRACKER_DATABASE_UNAVAILABLE ? TRACKER_DATABASE_UNAVAILABLE : null;
  }
}
