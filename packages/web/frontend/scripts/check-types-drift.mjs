#!/usr/bin/env node
/**
 * Drift check for `src/api/types.generated.ts`.
 *
 * Re-generates the TypeScript types to a temp file using
 * `openapi-typescript` against the committed `openapi.json`, then
 * diffs against the committed `types.generated.ts`. Exits 0 on
 * match, 1 on drift.
 *
 * Paired with the Python-side `scripts/check_openapi_drift.py`
 * which guards the JSON snapshot. Both must pass before merging
 * a backend schema change.
 *
 * Usage:
 *   npm run check:drift
 *
 * CI: invoke after `npm install` so `openapi-typescript` is
 * resolvable from `node_modules`.
 */
import { execSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(__dirname, "..");

const sourceJson = path.join(repoRoot, "openapi.json");
const committedTs = path.join(
  repoRoot, "src/api/types.generated.ts",
);

const tmp = mkdtempSync(path.join(tmpdir(), "cortex-types-drift-"));
const freshTs = path.join(tmp, "types.generated.ts");

try {
  execSync(
    `npx --no-install openapi-typescript ${sourceJson} -o ${freshTs}`,
    { cwd: repoRoot, stdio: ["ignore", "ignore", "inherit"] },
  );
} catch (e) {
  console.error("ERROR: openapi-typescript invocation failed.");
  process.exit(2);
}

const committed = readFileSync(committedTs, "utf8");
const fresh = readFileSync(freshTs, "utf8");

if (committed === fresh) {
  console.log("OK — types.generated.ts matches a fresh generation.");
  rmSync(tmp, { recursive: true, force: true });
  process.exit(0);
}

// Print a compact unified-ish diff so reviewers see what changed.
process.stderr.write(
  "DRIFT detected — types.generated.ts does not match a fresh\n" +
  "generation. Regenerate and commit:\n\n" +
  "    cd packages/web/frontend && npm run generate:types\n\n" +
  "--- diff (committed → fresh) ---\n",
);

const committedLines = committed.split("\n");
const freshLines = fresh.split("\n");
const max = Math.max(committedLines.length, freshLines.length);
let shown = 0;
for (let i = 0; i < max && shown < 30; i++) {
  const a = committedLines[i] ?? "";
  const b = freshLines[i] ?? "";
  if (a !== b) {
    process.stderr.write(`L${i + 1}\n- ${a}\n+ ${b}\n`);
    shown++;
  }
}
if (shown === 30) {
  process.stderr.write("… (truncated)\n");
}
rmSync(tmp, { recursive: true, force: true });
process.exit(1);
