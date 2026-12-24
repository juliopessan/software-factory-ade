import { expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import { render } from "../../../test/render";
import { factoryCard } from "./factoryBoard.fixtures";
import { FactoryBoardView } from "./FactoryBoardView";

const TITLE = '<img src="x" alt="injected">';

const evidence = {
  kind: "ci",
  note: "",
  ref: "javascript:alert(1)",
  by: "qa",
  ts: "",
};

it("shows untrusted text and unproven evidence, and closes the detail on Escape", async () => {
  await using screen = await render(
    <FactoryBoardView
      board={{
        state: "ready",
        cards: [
          factoryCard({
            title: TITLE,
            evidence: [
              { ...evidence, check: "passed", status: "PASS", stale: false, current: true },
              { ...evidence, check: "outdated", status: "PASS", stale: true, current: true },
              { ...evidence, check: "superseded", status: "PASS", stale: false, current: false },
              { ...evidence, check: "expired", status: "PASS", stale: true, current: false },
            ],
          }),
        ],
        unreadable: [{ fileName: "FF-002.json", reason: "invalid-card" }],
        omitted: 3,
      }}
    />,
  );

  await expect.element(screen.getByText("Arquivo de card ilegível: FF-002.json")).toBeVisible();
  await expect
    .element(screen.getByText(/^3 arquivos de card ficaram fora da leitura/))
    .toBeVisible();
  const card = screen.getByRole("button", { name: /FF-001/ });
  await expect.element(card.getByText(TITLE, { exact: true })).toBeVisible();

  (card.element() as HTMLElement).focus();
  await userEvent.keyboard("{Enter}");
  const dialog = page.getByRole("dialog");
  await expect.element(dialog.getByText(`FF-001 · ${TITLE}`, { exact: true })).toBeVisible();
  expect(document.querySelector('img[alt="injected"]')).toBeNull();
  expect(dialog.element().querySelector("a")).toBeNull();

  await expect.element(dialog.getByText("vencida: refazer", { exact: true })).toBeVisible();
  const passes = dialog.getByText("PASS", { exact: true }).elements();
  expect(passes).toHaveLength(3);
  const [currentPass, ...oldPasses] = passes;
  expect(currentPass!.className).toContain("success");
  for (const oldPass of oldPasses) {
    expect(oldPass.className).not.toContain("success");
    expect(oldPass.querySelector("svg")).toBeNull();
  }
  await expect.element(dialog.getByText("vencida", { exact: true })).toBeVisible();
  const badge = (status: string) => dialog.getByText(status, { exact: true }).element();
  expect(badge("NOT_RUN").className).not.toBe(currentPass!.className);
  expect(badge("NOT_RUN").className).not.toContain("success");

  // The page's Escape leaves /factory only for a key the detail did not claim.
  const reachedPage = vi.fn((event: KeyboardEvent) => event.defaultPrevented);
  window.addEventListener("keydown", reachedPage);
  using _listener = {
    [Symbol.dispose]: () => window.removeEventListener("keydown", reachedPage),
  };
  await userEvent.keyboard("{Escape}");
  await expect.element(dialog).not.toBeInTheDocument();
  expect(reachedPage.mock.results.filter((result) => result.value === false)).toEqual([]);
  await expect.element(card).toHaveFocus();
});
