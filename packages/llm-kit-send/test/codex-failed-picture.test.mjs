// Why a run made no picture: the shared cases of tests/formats/codex-failed-picture, which every language that runs
// codex's image tool answers alike. A program of its own replays one case in place of the stand-in codex; no network.
import assert from "node:assert/strict";
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { test } from "node:test";

import { CODEX_IMAGES_URL, withCodexImages } from "../dist/index.js";
import { machine } from "./codex-stand-in.mjs";
import { PACKAGE, readJson } from "./support.mjs";

const { cases } = readJson(join(PACKAGE, "..", "..", "tests", "formats", "codex-failed-picture", "cases.json"));

// It answers as codex does: its version, its login, and a run with the case's log on stderr and its events on stdout.
// The log is written only when the run's log filter asks for it, as codex does. Its app server is the stand-in's.
const program = (run) => `#!/usr/bin/env node
import { readFileSync } from "node:fs";
const args = process.argv.slice(2), run = ${JSON.stringify(run)};
if (args[0] === "--version") process.stdout.write("codex-cli 0.174.0\\n");
else if (args[0] === "login") process.stderr.write("Logged in using ChatGPT\\n");
else if (args[0] === "app-server") await import("./stand-in.mjs");
else {
  readFileSync(0);
  const say = (event) => process.stdout.write(JSON.stringify(event) + "\\n");
  say({ type: "thread.started", thread_id: "00000000-0000-7000-8000-000000000001" });
  if ((process.env.RUST_LOG ?? "").split(",").includes("codex_core::tools::router=error")) {
    process.stderr.write(run.log.map((line) => line + "\\n").join(""));
  }
  say({ type: "item.completed", item: { id: "item_1", type: "agent_message", text: run.said } });
  if (run.turn_error) {
    say({ type: "turn.failed", error: { message: run.turn_error } });
    process.exitCode = 1;
  }
}
`;

test("the shared cases are read", () => assert.ok(cases.length > 0));

for (const run of cases) {
  test(`why there is no picture: ${run.name}`, async (t) => {
    const m = machine(t);
    const script = process.platform === "win32" ? join(m.bin, "node_modules", "@openai", "codex", "bin", "codex.js") : m.executable;
    writeFileSync(join(dirname(script), "stand-in.mjs"), readFileSync(script));
    writeFileSync(script, program(run));
    const response = await withCodexImages(fetch, { env: m.env })(CODEX_IMAGES_URL, { method: "POST", body: JSON.stringify({ prompt: run.prompt ?? "p" }) });
    const { error } = await response.json();
    assert.equal(error.code, run.reason, error.message);
    assert.ok(error.message.includes(run.words), error.message);
  });
}
