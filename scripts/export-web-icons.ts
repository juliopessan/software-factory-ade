#!/usr/bin/env node

import * as NodeRuntime from "@effect/platform-node/NodeRuntime";
import * as NodeServices from "@effect/platform-node/NodeServices";
import * as Console from "effect/Console";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Path from "effect/Path";
import * as Schema from "effect/Schema";
import sharp from "sharp";

import { BRAND_ASSET_PATHS, DEVELOPMENT_PUBLIC_ICON_OVERRIDES } from "./lib/brand-assets.ts";
import { encodePngIco, WINDOWS_ICON_SIZES } from "./lib/icon-export.ts";

const SOURCE_GRID = 16;
const SVG_BASE_DENSITY = 72;

export class WebIconRenderError extends Schema.TaggedError<WebIconRenderError>()(
  "WebIconRenderError",
  { source: Schema.String, size: Schema.Int, cause: Schema.Defect() },
) {}

const WEB_ICON_VARIANTS = [
  {
    source: BRAND_ASSET_PATHS.developmentWebIconSvg,
    ico: BRAND_ASSET_PATHS.developmentWebFaviconIco,
    pngs: [
      [16, BRAND_ASSET_PATHS.developmentWebFavicon16Png],
      [32, BRAND_ASSET_PATHS.developmentWebFavicon32Png],
      [180, BRAND_ASSET_PATHS.developmentWebAppleTouchIconPng],
      [192, BRAND_ASSET_PATHS.developmentWebIcon192Png],
      [512, BRAND_ASSET_PATHS.developmentWebIcon512Png],
    ],
  },
  {
    source: BRAND_ASSET_PATHS.nightlyWebIconSvg,
    ico: BRAND_ASSET_PATHS.nightlyWebFaviconIco,
    pngs: [
      [16, BRAND_ASSET_PATHS.nightlyWebFavicon16Png],
      [32, BRAND_ASSET_PATHS.nightlyWebFavicon32Png],
      [180, BRAND_ASSET_PATHS.nightlyWebAppleTouchIconPng],
      [192, BRAND_ASSET_PATHS.nightlyWebIcon192Png],
      [512, BRAND_ASSET_PATHS.nightlyWebIcon512Png],
    ],
  },
  {
    source: BRAND_ASSET_PATHS.productionWebIconSvg,
    ico: BRAND_ASSET_PATHS.productionWebFaviconIco,
    pngs: [
      [16, BRAND_ASSET_PATHS.productionWebFavicon16Png],
      [32, BRAND_ASSET_PATHS.productionWebFavicon32Png],
      [180, BRAND_ASSET_PATHS.productionWebAppleTouchIconPng],
      [192, BRAND_ASSET_PATHS.productionWebIcon192Png],
      [512, BRAND_ASSET_PATHS.productionWebIcon512Png],
    ],
  },
] as const;

const exportWebIcons = Effect.gen(function* () {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const repositoryRoot = path.resolve(import.meta.dirname, "..");

  for (const variant of WEB_ICON_VARIANTS) {
    const svg = Buffer.from(yield* fs.readFile(path.join(repositoryRoot, variant.source)));
    const render = (size: number) =>
      Effect.tryPromise({
        try: () =>
          sharp(svg, { density: (SVG_BASE_DENSITY * size) / SOURCE_GRID })
            .resize(size, size)
            .png()
            .toBuffer(),
        catch: (cause) => new WebIconRenderError({ source: variant.source, size, cause }),
      });

    for (const [size, target] of variant.pngs) {
      yield* fs.writeFile(path.join(repositoryRoot, target), yield* render(size));
    }
    const renditions = yield* Effect.forEach(WINDOWS_ICON_SIZES, (size) =>
      render(size).pipe(Effect.map((contents) => ({ size, contents }))),
    );
    yield* fs.writeFile(path.join(repositoryRoot, variant.ico), encodePngIco(renditions));
    yield* Console.log(`Exported web icons from ${variant.source}`);
  }

  for (const { sourceRelativePath, targetRelativePath } of DEVELOPMENT_PUBLIC_ICON_OVERRIDES) {
    yield* fs.copyFile(
      path.join(repositoryRoot, sourceRelativePath),
      path.join(repositoryRoot, targetRelativePath),
    );
  }
});

if (import.meta.main) {
  exportWebIcons.pipe(Effect.provide(NodeServices.layer), NodeRuntime.runMain);
}
