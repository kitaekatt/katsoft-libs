// What a Codex run needs to know before it starts: which models this codex offers, and the hashes by which it trusts
// this package's own hook. Both come from one `codex app-server` (model/list and hooks/list), kept for an hour.
import { fileURLToPath } from "node:url";

import { programKey, run } from "./codex-process.js";
import type { Program } from "./codex-process.js";

/** The variable that names the run's hook folder to the hook script. */
export const HOOK_FOLDER = "LLM_KIT_CODEX_HOOK_DIR";
/** The family of the model that calls the image tool, when the caller names none. Its newest member is used. */
const FAMILY = "sol";
/** How long the models of a home are remembered, so that a newer one is found without a restart. */
const REMEMBERED_MS = 3_600_000;

/**
 * The hook's command as codex gives it to a shell: node and the script, quoted. On Windows codex runs a hook with
 * PowerShell (`-NoProfile -Command`), where `&` runs a quoted path; elsewhere with the account's shell (`zsh -c`,
 * `bash -c`). It is the same for every run, so codex's hash of the hook is asked once; the run's folder goes in the
 * environment.
 */
export function hookCommand(node: string = process.execPath,
  script: string = fileURLToPath(new URL("./codex-hook.js", import.meta.url)), platform: NodeJS.Platform = process.platform): string {
  if (platform === "win32") {
    // PowerShell takes a single-quoted word as it is, and ends it at any of these marks unless the mark is doubled.
    const word = (text: string) => `'${text.replace(/['\u2018\u2019\u201a\u201b]/g, "$&$&")}'`;
    return `& ${word(node)} ${word(script)}`;
  }
  const word = (text: string) => `'${text.replaceAll("'", `'\\''`)}'`;
  return `${word(node)} ${word(script)}`;
}

/**
 * The settings that add this package's hook around the image tool. A hook that fails before the call blocks the call,
 * so the tool does not run with the placeholder.
 */
export function hookSettings(command: string = hookCommand()): string[] {
  const hook = (more: string) => `[{matcher="image_gen.*",hooks=[{type="command",command=${JSON.stringify(command)},timeout=60${more}}]}]`;
  return ["features.hooks=true", `hooks.PreToolUse=${hook(',onFailure="block"')}`, `hooks.PostToolUse=${hook("")}`];
}

/** One model of this codex. */
export interface Model {
  readonly slug: string;
  /** Offered for selection: not hidden and not being retired. */
  readonly listed: boolean;
  /** Codex's own default. */
  readonly isDefault: boolean;
  /** The ids of its service tiers. */
  readonly tiers: readonly string[];
}

/** What a run takes from codex. */
export interface Setup {
  readonly models: readonly Model[];
  /** The `-c` setting that trusts this package's hook and no other. */
  readonly trust: string;
}

/** `gpt-<major>[.<minor>]-<family>`, the grammar of a member of a family. */
const MEMBER = /^gpt-(0|[1-9]\d*)(?:\.(0|[1-9]\d*))?-([a-z][a-z0-9]*)$/;
const version = (slug: string): readonly [number, number] => {
  const [, major, minor] = MEMBER.exec(slug)!;
  return [Number(major), Number(minor ?? 0)];
};

/**
 * The model and service tier of a run. `named` is a family (`sol`), which gives its newest offered member, or a slug,
 * which is used as it is; without it the family is sol. A null model leaves codex its own default. The tier is sent only
 * when the model lists it.
 */
export function chooseModel(models: readonly Model[], named: string | undefined, tier: string | null):
  { readonly model: string | null; readonly tier: string | null } {
  const family = named ?? FAMILY;
  const newest = models.filter((model) => model.listed && MEMBER.exec(model.slug)?.[3] === family)
    .map((model) => model.slug)
    .sort((a, b) => version(b)[0] - version(a)[0] || version(b)[1] - version(a)[1])[0];
  const model = newest ?? named ?? null;
  const entry = models.find((offered) => (model === null ? offered.isDefault : offered.slug === model));
  return { model, tier: tier !== null && entry?.tiers.includes(tier) ? tier : null };
}

const remembered = new Map<string, { readonly at: number; readonly setup: Setup }>();

/** Every JSON line codex has written so far. */
const answers = (stdout: readonly string[]): any[] => stdout.join("").split("\n").flatMap((line) => {
  try {
    return [JSON.parse(line)];
  } catch {
    return [];
  }
});

/**
 * The models and the hook trust of this codex for this home, asked from its app server, or remembered. No thread is
 * started, so no hook, model or tool runs. `quiet` leaves codex's own words out of an error: an imported login.
 */
export async function askCodex(program: Program, home: string, cwd: string, env: NodeJS.ProcessEnv, stop: AbortSignal,
  quiet: boolean): Promise<Setup> {
  const command = hookCommand();
  const key = JSON.stringify([programKey(program), home, command]);
  const known = remembered.get(key);
  if (known && Date.now() - known.at < REMEMBERED_MS) return known.setup;

  const settings = [...hookSettings(command), 'model_provider="openai"', "features.plugins=false", "features.remote_plugin=false",
    "features.apps=false"];
  const line = (message: object): string => `${JSON.stringify(message)}\n`;
  const models: any[] = [];
  let hooks: any[] | undefined;
  let listed = false;
  let fault: string | undefined;
  let id = 3;
  const read = new Set<number>();
  const stdout: string[] = [];
  const ended = await run(program, ["app-server", ...settings.flatMap((setting) => ["-c", setting])], {
    cwd, env, signal: stop, stdout,
    input: line({ id: 1, method: "initialize", params: { clientInfo: { name: "llm-kit-send", version: "1" } } })
      + line({ method: "initialized" }) + line({ id: 2, method: "model/list", params: {} })
      + line({ id: 3, method: "hooks/list", params: { cwds: [cwd] } }),
    answered: (soFar, send) => {
      for (const answer of answers(soFar)) {
        if (typeof answer?.id !== "number" || read.has(answer.id) || answer.method !== undefined) continue;
        read.add(answer.id);
        if (answer.error) fault = String(answer.error.message);
        else if (answer.id === 3) hooks = answer.result.data.flatMap((folder: any) => folder.hooks);
        else if (answer.id !== 1) {
          models.push(...answer.result.data);
          if (answer.result.nextCursor) send(line({ id: ++id, method: "model/list", params: { cursor: answer.result.nextCursor } }));
          else listed = true;
        }
      }
      return fault !== undefined || (listed && hooks !== undefined);
    },
  });
  stop.throwIfAborted();
  if (fault !== undefined || !listed || !hooks) {
    const words = quiet ? "" : `: ${fault ?? ended.stderr.replace(/\s+/g, " ").trim().slice(-300)}`;
    throw new Error(`codex app-server did not list its models and hooks (exit ${ended.code})${words}`);
  }
  // Codex names the hook and its hash itself: only what it lists as ours, from this command line, is trusted.
  const ours = hooks.filter((hook) => hook.source === "sessionFlags" && hook.command === command);
  if (ours.length !== 2) {
    throw new Error("codex does not list this package's hook (a managed requirement may forbid hooks), so no picture can be made");
  }
  const trust = ours.map((hook) => `${JSON.stringify(hook.key)}={trusted_hash=${JSON.stringify(hook.currentHash)}}`);
  const setup: Setup = {
    models: models.map((model) => ({
      slug: model.model, listed: !model.hidden && !model.upgrade, isDefault: model.isDefault === true,
      tiers: (model.serviceTiers ?? []).map((tier: any) => tier.id),
    })),
    trust: `hooks.state={${trust.join(",")}}`,
  };
  remembered.set(key, { at: Date.now(), setup });
  return setup;
}
