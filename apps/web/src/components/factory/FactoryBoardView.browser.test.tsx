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
              { ...evidence, check: "passed", status: "PASS", stale: false },
              { ...evidence, check: "outdated", status: "PASS", stale: true },
            ],
          }),
        ],
        unreadable: [{ fileName: "FF-002.json", reason: "invalid-card" }],
      }}
    />,
  );

  await expect.element(screen.getByText("Arquivo de card ilegível: FF-002.json")).toBeVisible();
  const card = screen.getByRole("button", { name: /FF-001/ });
  await expect.element(card.getByText(TITLE, { exact: true })).toBeVisible();

  (card.element() as HTMLElement).focus();
  await userEvent.keyboard("{Enter}");
  const dialog = page.getByRole("dialog");
  await expect.element(dialog.getByText(`FF-001 · ${TITLE}`, { exact: true })).toBeVisible();
  expect(document.querySelector('img[alt="injected"]')).toBeNull();
  expect(dialog.element().querySelector("a")).toBeNull();

  const badge = (status: string) => dialog.getByText(status, { exact: true }).element();
  await expect.element(dialog.getByText("vencida: refazer", { exact: true })).toBeVisible();
  expect(badge("NOT_RUN").className).not.toBe(badge("PASS").className);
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
