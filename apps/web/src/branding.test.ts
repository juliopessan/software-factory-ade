// @effect-diagnostics nodeBuiltinImport:off - reads index.css from disk.
import * as NodeFS from "node:fs";
import * as NodePath from "node:path";
import * as NodeURL from "node:url";

import { PRODUCT_NAME } from "@t3tools/shared/productName";
import { expect, it } from "vite-plus/test";

import indexHtml from "../index.html?raw";
import manifest from "../public/manifest.webmanifest?raw";
import mascotSource from "./components/chat/FactoryMascot.tsx?raw";

// Read from disk: Vitest empties CSS imports, `?raw` included.
const appCss = NodeFS.readFileSync(
  NodePath.join(NodePath.dirname(NodeURL.fileURLToPath(import.meta.url)), "index.css"),
  "utf8",
);

it("keeps the static title, splash, and manifest on the product name", () => {
  expect(indexHtml).toContain(`<title>${PRODUCT_NAME} (Beta)</title>`);
  expect(indexHtml).toContain(`aria-label="${PRODUCT_NAME}"`);
  expect(JSON.parse(manifest).name).toBe(PRODUCT_NAME);
});

it("draws the splash mascot with the chat mascot's paths and colors", () => {
  const svg = indexHtml.match(/<svg id="boot-mascot"[\s\S]*?<\/svg>/)?.[0] ?? "";
  const paths = [...svg.matchAll(/\sd="([^"]+)"/g)].map((match) => match[1]);
  expect(paths.length).toBeGreaterThan(0);
  for (const path of paths) expect(mascotSource).toContain(`"${path}"`);

  const used = [...indexHtml.matchAll(/\bfill(?:="|: )(#[0-9a-f]{6})/g)].map((match) => match[1]);
  const palette = [...appCss.matchAll(/--color-mascot-[\w-]+: (#[0-9a-f]{6});/g)].map(
    (match) => match[1],
  );
  expect(new Set(used)).toEqual(new Set(palette));
});
