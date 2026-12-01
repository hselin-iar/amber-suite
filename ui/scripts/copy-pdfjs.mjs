// Copies the pdf.js worker, cMaps, standard fonts and wasm into public/pdfjs so react-pdf never
// reaches a CDN (CR-overall-34: "react-pdf with local worker, cMaps, fonts and wasm").
import { cpSync, mkdirSync, existsSync } from "node:fs";
import { dirname, join } from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const pdfjs = dirname(require.resolve("pdfjs-dist/package.json", { paths: [dirname(require.resolve("react-pdf"))] }));
const out = join(root, "public", "pdfjs");
mkdirSync(out, { recursive: true });
cpSync(join(pdfjs, "build", "pdf.worker.min.mjs"), join(out, "pdf.worker.min.mjs"));
for (const dir of ["cmaps", "standard_fonts", "wasm", "iccs"]) {
  const src = join(pdfjs, dir);
  if (existsSync(src)) cpSync(src, join(out, dir), { recursive: true });
}
console.log(`pdf.js assets copied to ${out}`);
