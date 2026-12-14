// Playwright Test configuration for journey.spec.cjs (global Playwright 1.65.2).
"use strict";
const os = require("os");
const path = require("path");
const { defineConfig } = require(process.env.PLAYWRIGHT_TEST_PATH || "/usr/local/lib/node_modules/playwright/test");

module.exports = defineConfig({
  testDir: __dirname,
  testMatch: /journey\.spec\.cjs$/,
  timeout: 60000,
  reporter: [["list"]],
  outputDir: process.env.PW_OUTPUT_DIR || path.join(os.tmpdir(), "codemedia-journey-results"),
  use: {
    browserName: "chromium",
    trace: "retain-on-failure",
    launchOptions: { args: ["--autoplay-policy=document-user-activation-required"] },
  },
});
