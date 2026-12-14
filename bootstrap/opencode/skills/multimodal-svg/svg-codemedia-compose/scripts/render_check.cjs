// Load SVG files in headless Chromium and report console errors, page errors,
// the player state and the animation count.
// Usage: node render_check.cjs [--blocked] [--wait 1500] <file.svg>...
//   default   Chromium runs with --autoplay-policy=no-user-gesture-required, so a file
//             with audio should reach data-audio-state="playing".
//   --blocked --autoplay-policy=document-user-activation-required (what a normal browser does on load);
//             expect "autoplay-blocked".
// Needs Playwright (global install: /usr/local/lib/node_modules/playwright, or set
// PLAYWRIGHT_PATH). Prints JSON per file; exit 1 when any file has an error, exit 2 on a usage
// error (unknown option, --wait without a non-negative number of milliseconds, no file).
"use strict";
const path = require("path");

function usage(message) {
  process.stderr.write(`render_check.cjs: ${message}\nUsage: node render_check.cjs [--blocked] [--wait 1500] <file.svg>...\n`);
  process.exit(2);
}

let blocked = false;
let wait = 1500;
const files = [];
const args = process.argv.slice(2);
for (let i = 0; i < args.length; i++) {
  const a = args[i];
  if (a === "--blocked") blocked = true;
  else if (a === "--wait") {
    const v = args[++i];
    if (v === undefined || v.startsWith("--")) usage("--wait needs a value in milliseconds");
    if (!/^\d+(\.\d+)?$/.test(v)) usage(`--wait value ${JSON.stringify(v)} is not a non-negative number of milliseconds`);
    wait = Number(v);
  } else if (a.startsWith("-")) usage(`unknown option ${a}`);
  else files.push(a);
}
if (!files.length) usage("no SVG file given");

const pw = require(process.env.PLAYWRIGHT_PATH || "/usr/local/lib/node_modules/playwright");

(async () => {
  const browser = await pw.chromium.launch({
    args: [blocked ? "--autoplay-policy=document-user-activation-required" : "--autoplay-policy=no-user-gesture-required"],
  });
  let failed = 0;
  const results = [];
  for (const file of files) {
    const page = await browser.newPage({ viewport: { width: 1024, height: 576 } });
    const errors = [];
    page.on("console", (m) => { if (m.type() === "error") errors.push("console: " + m.text()); });
    page.on("pageerror", (e) => errors.push("pageerror: " + e.message));
    // Untrusted files: allow only local file: and data: requests (no network).
    await page.route("**/*", (r) => (/^(file|data):/.test(r.request().url()) ? r.continue() : r.abort()));
    await page.goto("file://" + path.resolve(file), { waitUntil: "load" });
    const t0 = Date.now();
    // Playwright's page.evaluate runs with a user gesture, which would unblock autoplay:
    // with --blocked, stay idle until the player's autoplay attempt has timed out.
    if (blocked) await page.waitForTimeout(Math.max(wait, 1500));
    // Wait for the player to leave "starting" (decode time grows with audio length).
    while (Date.now() - t0 < wait) {
      const s = await page.evaluate(() => document.documentElement.getAttribute("data-audio-state"));
      if (s && s !== "starting" && Date.now() - t0 >= Math.min(wait, 300)) break;
      await page.waitForTimeout(100);
    }
    const state = await page.evaluate(() => ({
      root: document.documentElement.localName,
      audioState: document.documentElement.getAttribute("data-audio-state"),
      visualState: document.documentElement.getAttribute("data-visual-state"),
      audioError: document.documentElement.getAttribute("data-audio-error"),
      animations: document.getAnimations ? document.getAnimations().length : -1,
      smil: document.querySelectorAll("animate, animateTransform, animateMotion, set").length,
      parseError: document.getElementsByTagName("parsererror").length > 0,
    }));
    if (state.parseError) errors.push("XML parse error");
    if (errors.length) failed++;
    results.push({ file: path.basename(file), errors, ...state });
    await page.close();
  }
  await browser.close();
  console.log(JSON.stringify(results, null, 1));
  process.exit(failed ? 1 : 0);
})();
