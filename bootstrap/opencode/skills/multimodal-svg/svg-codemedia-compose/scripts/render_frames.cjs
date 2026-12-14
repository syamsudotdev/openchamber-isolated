// Render frames of an animated SVG at exact times, and compare PNG files pixel by pixel.
// Usage:
//   node render_frames.cjs <file.svg> <out_dir> --times 0,1.5,3 [--size 1024x576]
//       Pauses every animation (CSS/Web Animations and SMIL), seeks it to t seconds,
//       hides the player's play hint, and writes <out_dir>/<stem>-t<ms>.png per time.
//       Audio does not play (autoplay is blocked), so the player does not move the clock.
//   node render_frames.cjs --compare <a.png> <b.png> [--threshold 0]
//       Decodes both PNGs in Chromium and prints the share of pixels whose RGBA differs
//       by more than --threshold in any channel, plus byte identity.
// Needs Playwright (global install, or PLAYWRIGHT_PATH). Prints JSON.
"use strict";
const fs = require("fs");
const path = require("path");
const pw = require(process.env.PLAYWRIGHT_PATH || "/usr/local/lib/node_modules/playwright");

function opt(args, name, dflt) {
  const i = args.indexOf(name);
  return i >= 0 ? args[i + 1] : dflt;
}

async function compare(browser, a, b, threshold) {
  const page = await browser.newPage();
  const da = "data:image/png;base64," + fs.readFileSync(a).toString("base64");
  const db = "data:image/png;base64," + fs.readFileSync(b).toString("base64");
  const res = await page.evaluate(async ([da, db, thr]) => {
    const load = (src) => new Promise((ok, bad) => { const im = new Image(); im.onload = () => ok(im); im.onerror = bad; im.src = src; });
    const [ia, ib] = await Promise.all([load(da), load(db)]);
    if (ia.width !== ib.width || ia.height !== ib.height) return { sizeMismatch: true };
    const px = (im) => {
      const c = document.createElement("canvas");
      c.width = im.width; c.height = im.height;
      const ctx = c.getContext("2d");
      ctx.drawImage(im, 0, 0);
      return ctx.getImageData(0, 0, im.width, im.height).data;
    };
    const pa = px(ia), pb = px(ib);
    let diff = 0;
    for (let i = 0; i < pa.length; i += 4) {
      if (Math.abs(pa[i] - pb[i]) > thr || Math.abs(pa[i + 1] - pb[i + 1]) > thr ||
          Math.abs(pa[i + 2] - pb[i + 2]) > thr || Math.abs(pa[i + 3] - pb[i + 3]) > thr) diff++;
    }
    return { width: ia.width, height: ia.height, differentPixels: diff, share: diff / (pa.length / 4) };
  }, [da, db, threshold]);
  await page.close();
  res.byteIdentical = Buffer.compare(fs.readFileSync(a), fs.readFileSync(b)) === 0;
  return res;
}

(async () => {
  const args = process.argv.slice(2);
  const browser = await pw.chromium.launch({ args: ["--autoplay-policy=document-user-activation-required"] });
  if (args[0] === "--compare") {
    const res = await compare(browser, args[1], args[2], Number(opt(args, "--threshold", "0")));
    console.log(JSON.stringify({ a: args[1], b: args[2], ...res }));
    await browser.close();
    return;
  }
  const [file, outDir] = args;
  const times = opt(args, "--times", "0").split(",").map(Number);
  const [w, h] = opt(args, "--size", "1024x576").split("x").map(Number);
  fs.mkdirSync(outDir, { recursive: true });
  const page = await browser.newPage({ viewport: { width: w, height: h } });
  const errors = [];
  page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  page.on("pageerror", (e) => errors.push(e.message));
  // Untrusted files: allow only local file: and data: requests (no network).
  await page.route("**/*", (r) => (/^(file|data):/.test(r.request().url()) ? r.continue() : r.abort()));
  await page.goto("file://" + path.resolve(file), { waitUntil: "load" });
  // Stay idle until the player's autoplay attempt (700 ms) has failed: page.evaluate runs with
  // a user gesture and would otherwise let the audio clock take over the animations.
  await page.waitForTimeout(1500);
  const frames = [];
  for (const t of times) {
    const info = await page.evaluate(async (ms) => {
      const svg = document.documentElement;
      const hint = document.getElementById("codeaudio-play-hint");
      if (hint) hint.setAttribute("display", "none");
      if (svg.pauseAnimations) { svg.pauseAnimations(); svg.setCurrentTime(ms / 1000); }
      const anims = document.getAnimations ? document.getAnimations() : [];
      for (const a of anims) { a.pause(); a.currentTime = ms; }
      await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
      return { animations: anims.length };
    }, Math.round(t * 1000));
    const out = path.join(outDir, `${path.basename(file, ".svg")}-t${Math.round(t * 1000)}.png`);
    await page.screenshot({ path: out });
    frames.push({ t, png: out, ...info });
  }
  await browser.close();
  console.log(JSON.stringify({ file, errors, frames }, null, 1));
  process.exit(errors.length ? 1 : 0);
})();
