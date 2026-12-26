// Fits and joins pictures with sharp, an optional peer dependency that is loaded on first use. No export here names a
// sharp type, so the shipped declarations need no sharp.

/** A picture and its format (`png`, `jpeg`, `webp` or `gif`). */
export interface Picture {
  readonly type: string;
  readonly data: Buffer;
}

/** Codex's image tool refuses more pictures than this. */
export const MOST_PICTURES = 5;

/** sharp, or an error that says which package is missing. */
export async function loadSharp() {
  try {
    return (await import("sharp")).default;
  } catch (error) {
    throw new Error(`the sharp package is needed to fit or join pictures and could not be loaded; add sharp to your application (npm install sharp). ${(error as Error).message.split("\n")[0]}`);
  }
}

async function sizeOf(data: Buffer): Promise<{ width: number; height: number }> {
  const sharp = await loadSharp();
  const { width, height } = await sharp(data).metadata();
  return { width, height };
}

/**
 * The pictures codex gets, in their order, with the overlay last: the overlay is scaled to the first reference's size,
 * and past {@link MOST_PICTURES} the last references become one row, side by side at one height. `joined` holds the
 * numbers (from 1) of the references in that row.
 */
export async function arrange(references: readonly Picture[], overlay: Picture | null): Promise<{ pictures: Picture[]; joined: number[] }> {
  let pictures = [...references];
  let joined: number[] = [];
  if (references.length + (overlay ? 1 : 0) > MOST_PICTURES) {
    const sharp = await loadSharp();
    const alone = MOST_PICTURES - 1 - (overlay ? 1 : 0);
    const row = references.slice(alone);
    const height = Math.max(...await Promise.all(row.map(async ({ data }) => (await sharp(data).rotate().toBuffer({ resolveWithObject: true })).info.height)));
    const panels = await Promise.all(row.map(({ data }) => sharp(data).rotate().resize({ height }).png().toBuffer({ resolveWithObject: true })));
    let width = 0;
    const composite = panels.map(({ data, info }) => {
      const left = width;
      width += info.width;
      return { input: data, left, top: 0 };
    });
    const data = await sharp({ create: { width, height, channels: 3, background: "white" } }).composite(composite).png().toBuffer();
    pictures = [...references.slice(0, alone), { type: "png", data }];
    joined = row.map((_, i) => alone + i + 1);
  }
  if (!overlay) return { pictures, joined };
  const first = references[0];
  if (!first) return { pictures: [overlay], joined };
  const sharp = await loadSharp();
  const data = await sharp(overlay.data).resize({ ...await sizeOf(first.data), fit: "fill" }).png().toBuffer();
  return { pictures: [...pictures, { type: "png", data }], joined };
}

/** The made picture at `size` (scaled to cover it, the rest cut evenly) and in `format`; unchanged when it needs neither. */
export async function fit(made: Picture, size: { width: number; height: number } | null, format: string | null): Promise<Buffer> {
  const type = format ?? made.type;
  if (!size && type === made.type) return made.data;
  const sharp = await loadSharp();
  const picture = sharp(made.data);
  if (size) picture.resize({ ...size, fit: "cover", position: "centre" });
  if (type === "jpeg") picture.jpeg({ quality: 95 });
  else if (type === "webp") picture.webp({ quality: 95 });
  else picture.png();
  return picture.toBuffer();
}
