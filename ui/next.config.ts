import type { NextConfig } from "next";

// Offline console (DOC3-overall §3.11): no CDN, no remote fonts, no telemetry. Every asset is
// bundled or served from /public (the pdf.js worker, cMaps, standard fonts and wasm are copied
// there by scripts/copy-pdfjs.mjs). The browser only ever talks to this origin; /api/v1/* is
// proxied server-side to the Amber HTTP API on the local host.
const config: NextConfig = {
  reactStrictMode: true,
  poweredByHeader: false,
  productionBrowserSourceMaps: false,
  images: { unoptimized: true },
  typedRoutes: false,
};

export default config;
