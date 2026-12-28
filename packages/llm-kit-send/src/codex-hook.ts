// The script codex runs around its image tool in a run of withCodexImages (codex-setup.ts). Before the call it puts the
// run's exact prompt in the place of the word the model wrote; after it, it records which call ran and whether it ran
// with that prompt. It reads its stdin and the run's folder, which the environment names, and writes only there. The
// prompt is never on a command line.
import { readFileSync, renameSync, writeFileSync } from "node:fs";
import path from "node:path";
import { text } from "node:stream/consumers";

const folder = process.env.LLM_KIT_CODEX_HOOK_DIR;
if (!folder) throw new Error("LLM_KIT_CODEX_HOOK_DIR names no folder");
// Read as a stream: stdin can be a pipe that a plain file read does not wait for.
const call = JSON.parse(await text(process.stdin));
const prompt = readFileSync(path.join(folder, "prompt.txt"), "utf8");

if (call.hook_event_name === "PreToolUse") {
  const answer = JSON.stringify({
    hookSpecificOutput: { hookEventName: "PreToolUse", permissionDecision: "allow", updatedInput: { ...call.tool_input, prompt } },
  });
  // ASCII only: PowerShell, which runs the hook on Windows, can read a program's output in the console's code page.
  process.stdout.write(answer.replace(/[\u007f-\uffff]/g, (mark) => `\\u${mark.charCodeAt(0).toString(16).padStart(4, "0")}`));
} else if (call.hook_event_name === "PostToolUse") {
  // Codex runs this after the tool has saved its picture, with the input the tool really had. Written whole, then
  // renamed: the package reads it while codex runs.
  const part = path.join(folder, `part-${process.pid}`);
  writeFileSync(part, call.tool_use_id);
  renameSync(part, path.join(folder, call.tool_input?.prompt === prompt ? "exact" : "changed"));
} else {
  throw new Error(`unknown hook event ${call.hook_event_name}`);
}
