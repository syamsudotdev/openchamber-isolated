// Audio/animation sync check on a composed SVG.
// Usage: node sync_check.cjs <composed.svg> [--samples 12]
// Chromium runs with the autoplay flag, so the player starts by itself. While the audio plays,
// the script reads data-playback-time p and every document.getAnimations() currentTime in the
// same task and checks |currentTime - p*1000| <= 1 ms. Then it calls the player's seek(p) for
// fixed positions (0, T/4, T/2, 3T/4, T) after playback ends and checks the same relation.
// Prints JSON; exit 1 on any mismatch, console error or timeout.
"use strict";
const path = require("path");
const pw = require(process.env.PLAYWRIGHT_PATH || "/usr/local/lib/node_modules/playwright");

(async () => {
  const args = process.argv.slice(2);
  const file = args[0];
  const n = Number(args[args.indexOf("--samples") + 1] || 12) || 12;
  const browser = await pw.chromium.launch({ args: ["--autoplay-policy=no-user-gesture-required"] });
  const page = await browser.newPage();
  const errors = [];
  page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto("file://" + path.resolve(file), { waitUntil: "load" });
  await page.waitForFunction(() => document.documentElement.getAttribute("data-audio-state") === "playing", null, { timeout: 15000 });
  const duration = await page.evaluate(() => window.CodeAudio.player.state.duration);
  const playing = [];
  for (let i = 0; i < n; i++) {
    const s = await page.evaluate(() => ({
      p: Number(document.documentElement.getAttribute("data-playback-time")),
      state: document.documentElement.getAttribute("data-audio-state"),
      times: document.getAnimations().map((a) => a.currentTime),
    }));
    if (s.state === "playing") playing.push(s);
    await page.waitForTimeout((duration * 1000) / (n + 2));
  }
  await page.waitForFunction(() => document.documentElement.getAttribute("data-audio-state") === "ended", null, { timeout: (duration + 5) * 1000 });
  const seeks = [];
  for (const f of [0, 0.25, 0.5, 0.75, 1]) {
    seeks.push(await page.evaluate((p) => {
      window.CodeAudio.player.seek(p);
      return { p: Number(document.documentElement.getAttribute("data-playback-time")),
        times: document.getAnimations().map((a) => a.currentTime) };
    }, f * duration));
  }
  await browser.close();
  const worst = (rows) => Math.max(0, ...rows.flatMap((r) => r.times.map((t) => Math.abs(t - r.p * 1000))));
  const animCounts = [...new Set([...playing, ...seeks].map((r) => r.times.length))];
  const result = {
    file: path.basename(file), duration, playingSamples: playing.length, seekSamples: seeks.length,
    animations: animCounts, maxErrorPlayingMs: worst(playing), maxErrorSeekMs: worst(seeks),
    positionsSeen: playing.map((r) => r.p), errors,
  };
  result.pass = errors.length === 0 && playing.length >= 3 && animCounts.every((c) => c > 0)
    && result.maxErrorPlayingMs <= 1 && result.maxErrorSeekMs <= 1;
  console.log(JSON.stringify(result, null, 1));
  process.exit(result.pass ? 0 : 1);
})().catch((e) => { console.error(e.message); process.exit(1); });
