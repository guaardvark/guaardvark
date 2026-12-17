// Global frontend configuration
// Poll interval for the system metrics dashboard in milliseconds.
// Adjustable via the VITE_METRICS_POLL_MS environment variable. Each reading
// runs nvidia-smi on the server, which keeps one reading for a second, so
// polling faster than that only returns the same numbers.
export const METRICS_POLL_INTERVAL_MS = Math.max(
  1000,
  Number(import.meta.env.VITE_METRICS_POLL_MS) || 2000,
);
