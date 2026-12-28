import { readFileSync, statSync } from "node:fs";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";

const frontendRoot = fileURLToPath(new URL("../", import.meta.url));
const distRoot = resolve(frontendRoot, "dist");
const manifestPath = resolve(distRoot, ".vite", "manifest.json");

const budgets = {
  entryBytes: 550 * 1024,
  analyticsBytes: 500 * 1024,
};

function fail(message) {
  console.error(`Bundle budget check failed: ${message}`);
  process.exitCode = 1;
}

let manifest;
try {
  manifest = JSON.parse(readFileSync(manifestPath, "utf8"));
} catch (error) {
  fail(`Unable to read Vite manifest at ${manifestPath}: ${error.message}`);
  process.exit();
}

const jsEntries = Object.entries(manifest).filter(
  ([, chunk]) => chunk.isEntry && chunk.file.endsWith(".js"),
);

if (jsEntries.length !== 1) {
  fail(`Expected exactly one eager JavaScript entry, found ${jsEntries.length}.`);
} else {
  const [entryKey, entry] = jsEntries[0];
  const size = statSync(resolve(distRoot, entry.file)).size;
  console.log(
    `Eager entry: ${entry.file} — ${(size / 1024).toFixed(1)} KiB / ${(budgets.entryBytes / 1024).toFixed(0)} KiB`,
  );
  if (size > budgets.entryBytes) {
    fail(`Eager entry ${entryKey} exceeds the 550 KiB budget.`);
  }
}

const analyticsEntry = Object.entries(manifest).find(
  ([key, chunk]) =>
    key.endsWith("src/pages/admin/AdminAnalyticsPage.tsx") ||
    chunk.name === "AdminAnalyticsPage",
);

if (!analyticsEntry) {
  fail("AdminAnalyticsPage is missing from the Vite manifest.");
} else {
  const [analyticsKey, analytics] = analyticsEntry;
  if (!analytics.isDynamicEntry || analytics.isEntry) {
    fail("AdminAnalyticsPage must remain a dynamic (lazy-loaded) route entry.");
  }

  const size = statSync(resolve(distRoot, analytics.file)).size;
  console.log(
    `Deferred analytics route: ${analytics.file} — ${(size / 1024).toFixed(1)} KiB / ${(budgets.analyticsBytes / 1024).toFixed(0)} KiB`,
  );
  if (size > budgets.analyticsBytes) {
    fail(`Deferred analytics chunk ${analyticsKey} exceeds the 500 KiB budget.`);
  }
}

if (process.exitCode) {
  process.exit(process.exitCode);
}

console.log("Bundle budgets passed.");
