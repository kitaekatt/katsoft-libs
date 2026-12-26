// The login of a Codex run: which home holds it, a login given as a credential string (for a server where nobody can
// sign in), and the check that it is a ChatGPT subscription. A credential goes into a file and nowhere else: not to a
// child's environment, a message or a record.
import { createHash } from "node:crypto";
import { existsSync, realpathSync } from "node:fs";
import { mkdir, mkdtemp, rename, rm, writeFile } from "node:fs/promises";
import { homedir } from "node:os";
import path from "node:path";

import { run } from "./codex-process.js";
import type { Program } from "./codex-process.js";

/** The variable that holds a credential string when the `login` option does not. It is not given to codex. */
const LOGIN_VARIABLE = "LLM_KIT_CODEX_LOGIN";
const PREFIX = "codex-login-1.";

/** A home, and the login to place in it before it is read. */
export interface Login {
  /** The CODEX_HOME codex runs with: absolute, because codex runs in another folder. */
  readonly home: string;
  /** The home the caller named (or `~/.codex`): the same, unless a credential has a folder of its own in it. */
  readonly base: string;
  /** The `auth.json` of an imported credential; null when the home's own login is used. */
  readonly imported: Buffer | null;
  /** Why the credential is not a subscription login, or null. */
  readonly refused: string | null;
}

const userHome = (env: NodeJS.ProcessEnv): string => (process.platform === "win32" ? env.USERPROFILE : env.HOME) || homedir();

/** The path with every link followed, as far as it exists. */
function realPath(file: string): string {
  if (existsSync(file)) return realpathSync.native(file);
  const parent = path.dirname(file);
  return parent === file ? file : path.join(realPath(parent), path.basename(file));
}

/** Whether `file` is `folder` or inside it. Mac and Windows file names ignore case. */
function inside(file: string, folder: string): boolean {
  const plain = (name: string) => (process.platform === "linux" ? realPath(name) : realPath(name).toLowerCase());
  const way = path.relative(plain(folder), plain(file));
  return !path.isAbsolute(way) && way.split(path.sep)[0] !== "..";
}

/**
 * The `auth.json` of a credential string, or why it is refused (the shared format llm-kit.codex-login/v1). No words
 * come from the value. `llm-kit login codex` makes a login of its own with no API key, so a string that holds one was
 * made by hand from someone's everyday login: a server must not get it. A home's own login is not read here.
 */
function readCredential(credential: string): Buffer | string {
  const encoded = credential.startsWith(PREFIX) ? credential.slice(PREFIX.length) : "";
  if (!/^[A-Za-z0-9_-]+$/.test(encoded) || encoded.length % 4 === 1) return `it is not "${PREFIX}" and unpadded base64url`;
  const bytes = Buffer.from(encoded, "base64url");
  let auth: any;
  try {
    auth = JSON.parse(new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes));
  } catch {
    auth = null;
  }
  if (!auth || typeof auth !== "object" || Array.isArray(auth)) return "it does not hold a JSON object";
  if (auth.OPENAI_API_KEY != null) return "it holds an API key (an API key is billed; llm-kit login codex makes a login without one)";
  if ((auth.auth_mode ?? "chatgpt") !== "chatgpt") return "it is not a ChatGPT login";
  const token = auth.tokens?.refresh_token;
  return typeof token === "string" && token ? bytes : "it holds no ChatGPT tokens";
}

/**
 * The home and login of a wrapper, read once. Without a credential the home is `home`, else `CODEX_HOME`, else
 * `~/.codex`. With one it is a folder of its own, named by the credential, in a home that must be named and must not
 * be a developer's `~/.codex`: a TypeError says so.
 */
export function readLogin(options: { readonly home?: string; readonly login?: string }, env: NodeJS.ProcessEnv): Login {
  const named = options.home ?? (env.CODEX_HOME || undefined);
  const credential = options.login || env[LOGIN_VARIABLE];
  if (!credential) {
    const home = path.resolve(named ?? path.join(userHome(env), ".codex"));
    return { home, base: home, imported: null, refused: null };
  }
  if (!named) throw new TypeError("A Codex login credential needs a named home: set the home option or CODEX_HOME.");
  const base = path.resolve(named);
  if ([userHome(env), homedir()].some((user) => inside(base, path.join(user, ".codex")))) {
    throw new TypeError("A Codex login credential needs a home of its own: the named home is ~/.codex or inside it.");
  }
  const home = path.join(base, `login-${createHash("sha256").update(credential).digest("hex").slice(0, 16)}`);
  const read = readCredential(credential);
  return typeof read === "string" ? { home, base, imported: null, refused: read } : { home, base, imported: read, refused: null };
}

/**
 * Makes the home ready before its login is read: an imported login is written whole beside its place and renamed into
 * it. A folder that is there is used as it is, because codex may have renewed the login in it; nothing is replaced.
 */
export async function prepareHome({ home, imported }: Login): Promise<void> {
  if (!imported || existsSync(home)) return;
  await mkdir(path.dirname(home), { recursive: true, mode: 0o700 });
  const part = await mkdtemp(path.join(path.dirname(home), `.${path.basename(home)}-`));
  try {
    await writeFile(path.join(part, "auth.json"), imported, { mode: 0o600, flag: "wx" });
    await rename(part, home);
  } catch (error) {
    // Our own unfinished folder holds the login; it goes. Another process may have put its folder in the place.
    await rm(part, { recursive: true, force: true });
    if (!existsSync(home)) throw error;
  }
}

/** The words of a 401: both ways to have a login again. */
export const signInWords = (home: string): string => `Sign in on this machine (CODEX_HOME=${home} codex login --device-auth), `
  + `or import a new credential (run llm-kit login codex, then give its string as the login option or ${LOGIN_VARIABLE}).`;

/**
 * Why the home's login is not a ChatGPT subscription (any other login would be billed), or null when it is one. For an
 * imported login codex's words are left out: an error about its file could quote it.
 */
export async function checkLogin(program: Program, login: Login, cwd: string, env: NodeJS.ProcessEnv, stop: AbortSignal): Promise<string | null> {
  const stdout: string[] = [];
  const status = await run(program, ["login", "status"], { cwd, env, signal: stop, stdout });
  stop.throwIfAborted();
  const words = `${stdout.join("")}${status.stderr}`.replace(/\s+/g, " ").trim();
  if (status.code === 0 && words.includes("Logged in using ChatGPT")) return null;
  return login.imported ? "" : `codex login status said: ${words.slice(-300) || "nothing"}`;
}
