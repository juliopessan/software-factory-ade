import { PRODUCT_NAME } from "@t3tools/shared/productName";
import { expect, it } from "vite-plus/test";

import indexHtml from "../index.html?raw";
import manifest from "../public/manifest.webmanifest?raw";

it("keeps the static title, splash, and manifest on the product name", () => {
  expect(indexHtml).toContain(`<title>${PRODUCT_NAME} (Beta)</title>`);
  expect(indexHtml).toContain(`aria-label="${PRODUCT_NAME}"`);
  expect(JSON.parse(manifest).name).toBe(PRODUCT_NAME);
});
