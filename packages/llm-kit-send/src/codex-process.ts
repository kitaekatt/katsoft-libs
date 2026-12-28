// The codex program: where it is, what it gets of the environment, and a run of it whose whole process tree can be
// ended. A tree is ended on an abort and when this process exits; no signal handler is installed here.
import { spawn, spawnSync } from "node:child_process";
import type { ChildProcess } from "node:child_process";
import { accessSync, constants, existsSync, readFileSync, readdirSync, realpathSync, statSync } from "node:fs";
import path from "node:path";

/** The codex that the ChatGPT app of a Mac brings. */
export const APP_CODEX = "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex";
const EXECUTABLE_VARIABLE = "LLM_KIT_CODEX_EXECUTABLE";

/** How to start a program: a file and its first arguments. */
export interface Program {
  readonly file: string;
  readonly args: readonly string[];
}

function isProgram(file: string, windows: boolean): boolean {
  if (windows) return existsSync(file);
  try {
    accessSync(file, constants.X_OK);
    return statSync(file).isFile();
  } catch {
    return false;
  }
}

/**
 * npm's Windows shim is a .cmd, which starts only through a shell, so the script it names runs with node. A global
 * install has the package beside the shim; a project's dependency has its shim in node_modules/.bin.
 */
function npmShim(shim: string): Program | null {
  if (!existsSync(shim)) return null;
  const dir = path.dirname(shim);
  const script = [path.join(dir, "node_modules"), path.dirname(dir)]
    .map((modules) => path.join(modules, "@openai", "codex", "bin", "codex.js")).find((file) => existsSync(file));
  return script ? { file: process.execPath, args: [script] } : null;
}

function onPath(name: string, env: NodeJS.ProcessEnv, windows: boolean): Program | null {
  for (const dir of (env.PATH ?? env.Path ?? "").split(windows ? ";" : ":").filter(Boolean)) {
    const file = path.resolve(dir, name);
    if (!windows) {
      if (isProgram(file, windows)) return { file, args: [] };
      continue;
    }
    if (file.toLowerCase().endsWith(".exe") && existsSync(file)) return { file, args: [] };
    if (existsSync(`${file}.exe`)) return { file: `${file}.exe`, args: [] };
    const shim = npmShim(`${file}.cmd`);
    if (shim) return shim;
  }
  return null;
}

/**
 * The codex to start: `executable`, else `LLM_KIT_CODEX_EXECUTABLE` (each a name on PATH or an absolute path), else
 * `codex` on PATH, else the one of the Mac's ChatGPT app. A string says why there is none.
 */
export function findCodex(executable: string | undefined, env: NodeJS.ProcessEnv, platform: NodeJS.Platform = process.platform,
  app: string = APP_CODEX): Program | string {
  const windows = platform === "win32";
  const named = executable ?? env[EXECUTABLE_VARIABLE];
  const from = executable === undefined ? EXECUTABLE_VARIABLE : "the executable option";
  if (named === undefined) {
    const found = onPath("codex", env, windows) ?? (platform === "darwin" && isProgram(app, false) ? { file: app, args: [] } : null);
    return found ?? "no codex program was found; install Codex (npm install -g @openai/codex), then run \"codex login\"";
  }
  if (!named.includes("/") && !(windows && named.includes("\\"))) {
    return (named && onPath(named, env, windows)) || `${from} names "${named}", which is not a program on PATH`;
  }
  if (!path.isAbsolute(named)) return `${from} holds "${named}"; give a name on PATH or an absolute path`;
  const program = windows && /\.cmd$/i.test(named) ? npmShim(named) : isProgram(named, windows) ? { file: named, args: [] } : null;
  return program ?? `there is no codex program at ${named} (${from})`;
}

// What codex gets of the environment: no provider key, no token and no other setting of the application.
const CHILD_NAMES = new Set(["HOME", "PATH", "TMPDIR", "USER", "LOGNAME", "LANG", "TERM", "HTTPS_PROXY", "NO_PROXY", "SSL_CERT_FILE",
  "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT",
  "TEMP", "TMP"]);

/** The environment of a codex run whose home is `home`: only the names above, so no key, token or login secret. */
export function childEnv(env: NodeJS.ProcessEnv, home: string): NodeJS.ProcessEnv {
  return { ...Object.fromEntries(Object.entries(env).filter(([name]) => CHILD_NAMES.has(name.toUpperCase()))), CODEX_HOME: home };
}

/** Each process's children, from /proc where there is one (a slim Linux image has no ps), else from ps. */
function childPids(): Map<number, number[]> {
  const pairs: [number, number][] = [];
  if (existsSync("/proc/self/stat")) {
    for (const name of readdirSync("/proc")) {
      if (!/^\d+$/.test(name)) continue;
      try {
        const stat = readFileSync(`/proc/${name}/stat`, "utf8");
        pairs.push([Number(name), Number(stat.slice(stat.lastIndexOf(")") + 2).split(" ")[1])]);
      } catch (error) {
        // It ended after the listing.
        if (!["ENOENT", "ESRCH"].includes((error as NodeJS.ErrnoException).code ?? "")) throw error;
      }
    }
  } else {
    const listing = spawnSync("/bin/ps", ["-A", "-o", "pid=,ppid="], { encoding: "utf8", env: {} });
    if (listing.status !== 0) throw new Error(`ps failed, so the processes of codex cannot be listed: ${listing.error?.message ?? listing.stderr}`);
    for (const line of listing.stdout.split("\n")) {
      const [pid, ppid] = line.trim().split(/\s+/).map(Number);
      if (pid && pid !== listing.pid) pairs.push([pid, ppid!]);
    }
  }
  const children = new Map<number, number[]>();
  for (const [pid, ppid] of pairs) {
    const list = children.get(ppid);
    if (list) list.push(pid);
    else children.set(ppid, [pid]);
  }
  return children;
}

function signalPid(pid: number, signal: NodeJS.Signals): void {
  try {
    process.kill(pid, signal);
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code !== "ESRCH") throw error; // it ended on its own
  }
}

/**
 * Ends `child` and every process below it, before it returns. Each one is stopped first, and the table is read again
 * until it shows no new one, so none can start another, or lose its parent, while the rest die.
 */
function endTree(child: ChildProcess): void {
  const root = child.pid;
  if (root === undefined) return;
  if (child.exitCode !== null || child.signalCode !== null) {
    // It has ended; a process it left that still holds a pipe must not keep the run open.
    child.stdout?.destroy();
    child.stderr?.destroy();
    return;
  }
  if (process.platform === "win32") {
    spawnSync(path.join(process.env.SYSTEMROOT ?? "C:\\Windows", "System32", "taskkill.exe"), ["/T", "/F", "/PID", String(root)], { windowsHide: true, env: {} });
    child.kill();
    return;
  }
  signalPid(root, "SIGSTOP");
  const found = new Set<number>();
  try {
    for (let added = true; added;) {
      added = false;
      const children = childPids();
      const pending = [root];
      for (let pid = pending.pop(); pid !== undefined; pid = pending.pop()) {
        for (const next of children.get(pid) ?? []) {
          pending.push(next);
          if (found.has(next)) continue;
          found.add(next);
          signalPid(next, "SIGSTOP");
          added = true;
        }
      }
    }
  } finally {
    // A stopped process is never left behind, even when the list of processes could not be read.
    for (const pid of found) signalPid(pid, "SIGKILL");
    child.kill("SIGKILL");
  }
}

const live = new Set<ChildProcess>();
const cleanups = new Set<() => void>();
let watching = false;

/** Listens, once, for the exit of this process: every codex tree is ended, then each cleanup runs. */
function watchExit(): void {
  if (watching) return;
  watching = true;
  process.on("exit", () => {
    for (const child of live) endTree(child);
    for (const work of cleanups) work();
  });
}

/** Runs `cleanup` if this process exits before the returned function is called; every codex tree is ended first. */
export function atExit(cleanup: () => void): () => void {
  watchExit();
  cleanups.add(cleanup);
  return () => cleanups.delete(cleanup);
}

/** How a run ended, with the end of its stderr. */
export interface Ended {
  readonly code: number | null;
  readonly stderr: string;
}

/**
 * Runs `program` with `input` on stdin until it has ended, and appends its stdout to `stdout` as it comes, and all of
 * its stderr to `log` when one is given. An abort
 * ends its whole process tree at once; the promise still resolves only when the program has ended.
 * With `answered`, stdin stays open: after each piece of stdout it gets all of it and a way to write more, and stdin
 * ends when it returns true.
 */
export function run(program: Program, args: readonly string[], options: {
  readonly cwd: string;
  readonly env: NodeJS.ProcessEnv;
  readonly signal: AbortSignal;
  readonly stdout: string[];
  readonly log?: string[];
  readonly input?: string;
  readonly answered?: (stdout: readonly string[], send: (more: string) => void) => boolean;
}): Promise<Ended> {
  const { cwd, env, signal, stdout, log, input = "", answered } = options;
  return new Promise((resolve, reject) => {
    signal.throwIfAborted();
    const child = spawn(program.file, [...program.args, ...args], { cwd, env, stdio: ["pipe", "pipe", "pipe"], windowsHide: true });
    let stderr = "";
    watchExit();
    live.add(child);
    const stop = () => endTree(child);
    signal.addEventListener("abort", stop, { once: true });
    const done = () => {
      signal.removeEventListener("abort", stop);
      live.delete(child);
    };
    let open = answered !== undefined;
    child.stdout.setEncoding("utf8").on("data", (chunk: string) => {
      stdout.push(chunk);
      if (open && answered!(stdout, (more) => child.stdin.write(more))) {
        open = false;
        child.stdin.end();
      }
    });
    child.stderr.setEncoding("utf8").on("data", (chunk: string) => { stderr = (stderr + chunk).slice(-600); log?.push(chunk); });
    // Codex can end before it has read its input: its exit code and its words tell why.
    child.stdin.on("error", () => {});
    child.on("error", (error) => { done(); reject(error); });
    child.on("close", (code) => { done(); resolve({ code, stderr }); });
    if (answered) child.stdin.write(input);
    else child.stdin.end(input);
  });
}

/** A name for one program as it is on disk now: an update in place gives another. */
export function programKey(program: Program): string {
  const target = statSync(realpathSync(program.args[0] ?? program.file));
  return JSON.stringify([program.file, ...program.args, target.size, target.mtimeMs]);
}

/** The programs that have passed the version check in this process. */
const passed = new Set<string>();

/** The first codex this package was checked with to hold its image tool's file reads to the run's permission profile. */
const OLDEST = "0.174.0";

/**
 * Why this codex cannot be used, or null. An older one may ignore the profile of a run and read any file a prompt names,
 * so it is not run. A program that passed is not asked again in this process.
 */
export async function checkVersion(program: Program, cwd: string, env: NodeJS.ProcessEnv, stop: AbortSignal): Promise<string | null> {
  const key = programKey(program);
  if (passed.has(key)) return null;
  const stdout: string[] = [];
  const asked = await run(program, ["--version"], { cwd, env, signal: stop, stdout });
  stop.throwIfAborted();
  const words = stdout.join("").trim().slice(-100);
  const version = /\d+\.\d+\.\d+/.exec(words)?.[0];
  if (asked.code === 0 && version && version.localeCompare(OLDEST, "en", { numeric: true }) >= 0) {
    passed.add(key);
    return null;
  }
  return `codex --version said "${words}". This package needs codex ${OLDEST} or newer, because an older one may read any `
    + "file of this user when a prompt names it: update codex (npm install -g @openai/codex@latest).";
}
