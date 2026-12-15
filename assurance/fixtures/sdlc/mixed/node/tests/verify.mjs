import { readFile } from "node:fs/promises";
import kleur from "kleur";

kleur.enabled = true;
const pyproject = await readFile("../pyproject.toml", "utf8");
const pinned = [...pyproject.matchAll(/idna==([\d.]+)/g)].map((m) => m[1]);
if (pinned.length !== 1) throw new Error("pyproject.toml must pin idna exactly once");
const expected = kleur.bold(`${pinned[0]}:xn--fa-hia.de\n`);
const actual = await readFile("generated/value.txt", "utf8");
if (actual !== expected) {
  throw new Error("prepared mixed Node service output does not match its input");
}
