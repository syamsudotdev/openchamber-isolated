// Option parsing of scripts/render_check.cjs. Usage: node render_check_args.cjs
// Expected behaviour (from the usage line "node render_check.cjs [--blocked] [--wait 1500] <file.svg>..."):
//   an unknown option, --wait without a value, a --wait value that is not a non-negative number,
//   or no file -> exit 2 and a message on stderr that names the problem, before Chromium starts;
//   valid options and an existing file -> exit 0 and a JSON array with one entry per file.
// Prints one JSON line per case and a summary; exit 1 when a case fails.
"use strict";
const path = require("path");
const { spawnSync } = require("child_process");

const SCRIPT = path.join(__dirname, "..", "scripts", "render_check.cjs");
const FILE = path.join(__dirname, "..", "..", "svg-codeimage", "assets", "example-lighthouse.svg");
const CASES = [
  // name, args, expected exit, text the stderr message must contain
  ["unknown option", ["--bogus", FILE], 2, "--bogus"],
  ["unknown option with =", ["--wait=300", FILE], 2, "--wait=300"],
  ["--wait without value (last)", [FILE, "--wait"], 2, "--wait"],
  ["--wait followed by an option", ["--wait", "--blocked", FILE], 2, "--wait"],
  ["--wait not a number", ["--wait", "abc", FILE], 2, "abc"],
  ["--wait negative", ["--wait", "-5", FILE], 2, "-5"],
  ["--wait empty", ["--wait", "", FILE], 2, "--wait"],
  ["no file", ["--wait", "300"], 2, "file"],
  ["valid", ["--wait", "300", FILE], 0, null],
];

let fails = 0;
for (const [name, args, wantCode, wantText] of CASES) {
  const r = spawnSync(process.execPath, [SCRIPT, ...args], { encoding: "utf8", timeout: 60000 });
  let ok = r.status === wantCode;
  if (ok && wantText !== null) ok = r.stderr.includes(wantText) && r.stdout.trim() === "";
  if (ok && wantCode === 0) {
    try { ok = JSON.parse(r.stdout).length === 1; } catch (e) { ok = false; }
  }
  fails += !ok;
  console.log(JSON.stringify({ case: name, pass: ok, args, exit: r.status, wantExit: wantCode,
    stderr: r.stderr.trim().slice(0, 200), stdoutChars: r.stdout.length }));
}
console.log(JSON.stringify({ check: "render_check args", cases: CASES.length, fails }));
process.exit(fails ? 1 : 0);
