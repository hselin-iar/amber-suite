// Fails when the built console references a remote font or a CDN (DOC3-overall §3.11 UI rules:
// no CDN, no remote fonts, telemetry off). Scans what the browser can load: the client bundle
// (.next/static), the prerendered pages (.next/server/app/*.html) and /public.
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";

const ROOT = new URL("..", import.meta.url).pathname;
const DIRS = [".next/static", ".next/server/app", "public"];
const PATTERNS = [
  /fonts\.googleapis\.com/,
  /fonts\.gstatic\.com/,
  /use\.typekit\.net/,
  /cdn\.jsdelivr\.net/,
  /unpkg\.com/,
  /cdnjs\.cloudflare\.com/,
  /esm\.sh/,
  /cdn\.skypack\.dev/,
  /vercel-insights|vitals\.vercel/,
  /google-analytics|googletagmanager/,
  /@font-face[^}]*url\(\s*["']?https?:/,
];

function* walk(dir) {
  let entries;
  try {
    entries = readdirSync(dir);
  } catch {
    return;
  }
  for (const name of entries) {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) yield* walk(path);
    else if (/\.(js|mjs|css|html|json|txt|map)$/.test(name)) yield path;
  }
}

let scanned = 0;
const hits = [];
for (const d of DIRS) {
  for (const file of walk(join(ROOT, d))) {
    scanned += 1;
    const text = readFileSync(file, "utf8");
    for (const re of PATTERNS) {
      const m = text.match(re);
      if (m) hits.push(`${relative(ROOT, file)}: ${m[0]}`);
    }
  }
}
if (scanned === 0) {
  console.error("check-offline: nothing to scan; run `npm run build` first");
  process.exit(2);
}
if (hits.length > 0) {
  console.error(`check-offline: ${hits.length} remote font/CDN reference(s):\n${hits.join("\n")}`);
  process.exit(1);
}
console.log(`check-offline: ${scanned} built files scanned, no remote font, CDN or analytics URL`);
