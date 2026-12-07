/**
 * The Amber API origin the console's server routes forward to (server side only). Local hosts
 * only, plus single-label service names from `AMBER_API_EXTRA_HOSTS` (entries with `.` or `:`
 * are ignored), so the console stays inside the deployment's network boundary.
 */
const LOCAL_HOSTS = new Set(["127.0.0.1", "localhost", "::1", "[::1]"]);

export function upstream(): URL {
  const url = new URL(process.env.AMBER_API_URL ?? "http://127.0.0.1:8765");
  const extra = (process.env.AMBER_API_EXTRA_HOSTS ?? "")
    .split(",")
    .map((h) => h.trim().toLowerCase())
    .filter((h) => h !== "" && !h.includes(".") && !h.includes(":")); // service names only
  if (!LOCAL_HOSTS.has(url.hostname) && !extra.includes(url.hostname)) {
    throw new Error(`AMBER_API_URL must be a local host, not ${url.hostname}`);
  }
  return url;
}
