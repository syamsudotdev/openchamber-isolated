// Read the animated transform and opacity of every ".<id>-motion" element at given times.
// Usage: node timing_probe.cjs <animated.svg> <id,id,...> <t1,t2,...>
// Animations are paused and seeked (document.getAnimations()), then getComputedStyle is read.
// Prints JSON lines {t, id, transform, opacity}.
"use strict";
const path = require("path");
const pw = require(process.env.PLAYWRIGHT_PATH || "/usr/local/lib/node_modules/playwright");

(async () => {
  const [file, idsArg, timesArg] = process.argv.slice(2);
  const ids = idsArg.split(",");
  const times = timesArg.split(",").map(Number);
  const browser = await pw.chromium.launch();
  const page = await browser.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  await page.goto("file://" + path.resolve(file), { waitUntil: "load" });
  for (const t of times) {
    const rows = await page.evaluate(([ids, ms]) => {
      for (const a of document.getAnimations()) { a.pause(); a.currentTime = ms; }
      return ids.map((id) => {
        const el = document.querySelector("." + id + "-motion");
        const cs = getComputedStyle(el);
        return { id, transform: cs.transform, opacity: Number(cs.opacity) };
      });
    }, [ids, t * 1000]);
    for (const r of rows) console.log(JSON.stringify({ t, ...r }));
  }
  if (errors.length) console.log(JSON.stringify({ errors }));
  await browser.close();
})();
