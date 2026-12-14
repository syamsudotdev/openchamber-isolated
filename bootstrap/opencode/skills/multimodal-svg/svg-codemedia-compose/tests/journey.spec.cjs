// User journey: open a composed SVG with sound blocked, click the scene, hear it to the end.
// Run: node /usr/local/lib/node_modules/playwright/cli.js test -c <this dir>/playwright.config.cjs
//      (env COMPOSED_SVG=<file.svg>; default ../assets/example-kettle.svg)
// Initial state: the composed SVG on disk; Chromium launched with
//   --autoplay-policy=document-user-activation-required (the normal browser policy).
// Actions: 1. open the file; 2. click the scene.
// Expected: data-audio-state is "autoplay-blocked" before the click; after the click it goes
//   "playing" then "ended" and no other state; data-visual-state is "ended" within the audio
//   duration + 1 s after the click; no console error or page error.
// Failure: any other state sequence, a console/page error, or a timeout.
"use strict";
const path = require("path");
const { test, expect } = require(process.env.PLAYWRIGHT_TEST_PATH || "/usr/local/lib/node_modules/playwright/test");

const file = path.resolve(process.env.COMPOSED_SVG || path.join(__dirname, "..", "assets", "example-kettle.svg"));

test("open, click, play to the end", async ({ page }) => {
  const errors = [];
  page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  page.on("pageerror", (e) => errors.push(e.message));

  await page.goto("file://" + file);
  // Playwright's evaluate/locator calls run with a user gesture, which would let the player's
  // autoplay attempt succeed. Stay idle until the attempt (700 ms) has timed out.
  await page.waitForTimeout(2000);
  const root = page.locator("svg").first();
  await expect(root).toHaveAttribute("data-audio-state", "autoplay-blocked", { timeout: 10000 });
  await expect(root).toHaveAttribute("data-visual-state", "waiting");
  const duration = await page.evaluate(() => window.CodeAudio.player.state.duration);
  expect(duration).toBeGreaterThan(0);

  // Record every later state change.
  await page.evaluate(() => {
    window.__states = [];
    new MutationObserver(() => {
      const s = document.documentElement.getAttribute("data-audio-state");
      if (window.__states[window.__states.length - 1] !== s) window.__states.push(s);
    }).observe(document.documentElement, { attributes: true, attributeFilter: ["data-audio-state"] });
  });

  const clickedAt = Date.now();
  await root.click({ position: { x: 40, y: 40 } });
  await expect(root).toHaveAttribute("data-audio-state", "playing", { timeout: 3000 });
  await expect(root).toHaveAttribute("data-visual-state", "ended", { timeout: (duration + 1) * 1000 });
  const elapsed = (Date.now() - clickedAt) / 1000;
  await expect(root).toHaveAttribute("data-audio-state", "ended");
  const states = await page.evaluate(() => window.__states);
  expect(states).toEqual(["playing", "ended"]);
  expect(elapsed).toBeLessThanOrEqual(duration + 1);
  expect(errors).toEqual([]);
});
