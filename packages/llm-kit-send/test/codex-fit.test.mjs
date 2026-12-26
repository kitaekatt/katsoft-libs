// The sizes and formats of the Codex route: the asked size and format, more pictures than codex takes, the overlay, and
// what happens without the sharp package. A stand-in codex program; no network.
import assert from "node:assert/strict";
import { cpSync, mkdirSync, writeFileSync } from "node:fs";
import { spawnSync } from "node:child_process";
import { join } from "node:path";
import { test } from "node:test";
import { pathToFileURL } from "node:url";

import sharp from "sharp";

import { CODEX_IMAGES_URL, withCodexImages } from "../dist/index.js";
import { PNG, machine } from "./codex-stand-in.mjs";
import { PACKAGE } from "./support.mjs";

const solid = (width, height, background) => sharp({ create: { width, height, channels: 3, background } }).png().toBuffer();
const reference = (bytes) => ({ type: "image_url", image_url: { url: `data:image/png;base64,${Buffer.from(bytes).toString("base64")}` } });
async function post(m, body) {
  const fetchImpl = withCodexImages(fetch, { env: m.env });
  const response = await fetchImpl(CODEX_IMAGES_URL, { method: "POST", body: JSON.stringify({ prompt: "A kite.", ...body }) });
  return { status: response.status, ...await response.json() };
}
/** The colour of one pixel. */
async function pixel(bytes, x, y) {
  const { data, info } = await sharp(bytes).raw().toBuffer({ resolveWithObject: true });
  const at = (y * info.width + x) * info.channels;
  return [...data.subarray(at, at + 3)].map((value) => (value > 200 ? 1 : value < 55 ? 0 : value));
}
const RED = [1, 0, 0], GREEN = [0, 1, 0], BLUE = [0, 0, 1];
/** A 300x100 picture: a red, a green and a blue third. */
async function thirds() {
  const green = await solid(100, 100, "#00ff00");
  const blue = await solid(100, 100, "#0000ff");
  return sharp({ create: { width: 300, height: 100, channels: 3, background: "#ff0000" } })
    .composite([{ input: green, left: 100, top: 0 }, { input: blue, left: 200, top: 0 }]).png().toBuffer();
}

test("the picture has the asked size, scaled to cover it and cut evenly, and the asked format", async (t) => {
  const m = machine(t);
  m.home.picture(await thirds());
  for (const format of ["png", "jpeg", "webp"]) {
    const answer = await post(m, { size: "50x50", output_format: format });
    assert.equal(answer.status, 200, answer.error?.message);
    const bytes = Buffer.from(answer.data[0].b64_json, "base64");
    const { width, height, format: made } = await sharp(bytes).metadata();
    assert.deepEqual([width, height, made], [50, 50, format]);
    assert.deepEqual([await pixel(bytes, 1, 25), await pixel(bytes, 48, 25)], [GREEN, GREEN], "both sides were cut, the middle stays");
  }
  const wide = await post(m, { size: "600x100" });
  const { width, height } = await sharp(Buffer.from(wide.data[0].b64_json, "base64")).metadata();
  assert.deepEqual([width, height], [600, 100]);
});

test("with no size the picture stays as it was made; another format alone converts it", async (t) => {
  const m = machine(t);
  const made = await thirds();
  m.home.picture(made);
  assert.equal((await post(m, {})).data[0].b64_json, made.toString("base64"));
  const jpeg = await post(m, { output_format: "jpeg" });
  const { width, height, format } = await sharp(Buffer.from(jpeg.data[0].b64_json, "base64")).metadata();
  assert.deepEqual([width, height, format], [300, 100, "jpeg"]);
});

test("more pictures than codex takes: the last references go as one row, and the prompt says which they are", async (t) => {
  const m = machine(t);
  const small = await Promise.all(["#111111", "#222222", "#333333", "#444444"].map((colour) => solid(8, 8, colour)));
  const six = [...small, await solid(20, 40, "#ff0000"), await solid(10, 10, "#0000ff")];
  assert.equal((await post(m, { input_references: six.map(reference) })).status, 200);
  const [call] = m.home.calls();
  assert.equal(call.images.length, 5);
  assert.deepEqual(call.images.slice(0, 4).map((image) => image.base64), small.map((bytes) => bytes.toString("base64")));
  const row = Buffer.from(call.images[4].base64, "base64");
  const { width, height } = await sharp(row).metadata();
  assert.deepEqual([width, height], [60, 40], "both panels at the height of the taller one");
  assert.deepEqual([await pixel(row, 10, 20), await pixel(row, 40, 20)], [RED, BLUE]);
  assert.match(call.prompt, /<prompt>Attached picture 5 is a row of 2 separate reference pictures\. From left to right they are Image 5, Image 6\.\nA kite\.<\/prompt>/);
});

test("the overlay counts, goes last and has the size of the first reference", async (t) => {
  const m = machine(t);
  const first = await solid(40, 30, "#111111");
  const others = await Promise.all([1, 2, 3, 4].map(() => solid(8, 8, "#00ff00")));
  const overlay = await solid(20, 20, "#0000ff");
  assert.equal((await post(m, { input_references: [first, ...others].map(reference), markup: reference(overlay) })).status, 200);
  const [call] = m.home.calls();
  assert.equal(call.images.length, 5);
  assert.equal(call.images[0].base64, first.toString("base64"), "the first reference stays the edit target");
  assert.deepEqual(call.images.slice(1, 3).map((image) => image.base64), others.slice(0, 2).map((bytes) => bytes.toString("base64")));
  const row = await sharp(Buffer.from(call.images[3].base64, "base64")).metadata();
  assert.deepEqual([row.width, row.height], [16, 8]);
  const last = Buffer.from(call.images[4].base64, "base64");
  const { width, height } = await sharp(last).metadata();
  assert.deepEqual([width, height], [40, 30]);
  assert.deepEqual(await pixel(last, 20, 15), BLUE);
  assert.match(call.prompt, /Attached picture 4 is a row of 2 [^\n]*Image 4, Image 5\.\nThe last attached picture is an overlay/);
});

test("without sharp, a request that needs it is a 502 that names the package, before codex runs; others are answered", async (t) => {
  const m = machine(t);
  // A copy of the built package where no package can be found.
  const bare = join(m.root, "bare");
  mkdirSync(bare);
  cpSync(join(PACKAGE, "dist"), join(bare, "dist"), { recursive: true });
  writeFileSync(join(bare, "package.json"), '{"type":"module"}');
  const script = join(bare, "host.mjs");
  writeFileSync(script, `import { CODEX_IMAGES_URL, withCodexImages } from ${JSON.stringify(pathToFileURL(join(bare, "dist", "index.js")).href)};
const fetchImpl = withCodexImages(fetch);
const ask = async (body) => {
  const response = await fetchImpl(CODEX_IMAGES_URL, { method: "POST", body: JSON.stringify({ prompt: "p", ...body }) });
  return [response.status, await response.json()];
};
const reference = { type: "image_url", image_url: { url: "data:image/png;base64,${PNG.toString("base64")}" } };
console.log(JSON.stringify([await ask({ size: "10x10" }), await ask({ output_format: "jpeg" }),
  await ask({ input_references: [reference, reference, reference, reference, reference, reference] }),
  await ask({ input_references: [reference], markup: reference }), await ask({ input_references: [reference], output_format: "png" })]));
`);
  const run = spawnSync(process.execPath, [script], { env: m.env, encoding: "utf8", timeout: 30_000 });
  assert.equal(run.status, 0, run.stderr);
  const answers = JSON.parse(run.stdout);
  for (const [status, body] of answers.slice(0, 4)) {
    assert.equal(status, 502);
    assert.equal(body.error.code, "codex_failed");
    assert.match(body.error.message, /sharp package/);
  }
  assert.equal(answers[4][0], 200);
  assert.equal(m.home.calls().length, 1, "no subscription was used for the four");
});
