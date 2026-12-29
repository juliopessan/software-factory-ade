import type { FactoryCard } from "@t3tools/contracts";
import { expect, it, vi } from "vite-plus/test";
import { cdp, page, userEvent } from "vite-plus/test/browser";

import "~/index.css";
import { act, render } from "../../../test/render";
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

const boardOf = (...cards: FactoryCard[]) => ({
  state: "ready" as const,
  cards,
  unreadable: [],
  omitted: 0,
});

const cardButton = (id: string) => document.querySelector<HTMLElement>(`[data-card="${id}"]`)!;

/** Holds the card's animation at one instant, so positions never depend on the clock. */
function freeze(id: string, time: number) {
  const [animation] = cardButton(id).getAnimations();
  animation!.pause();
  animation!.currentTime = time;
  const { x, y, width } = cardButton(id).getBoundingClientRect();
  return { x, y, width };
}

const movingGates = () =>
  Array.from(document.querySelectorAll<HTMLElement>("[data-gate]"))
    .filter((gate) => gate.getAnimations().length > 0)
    .map((gate) => gate.dataset.gate);

const setReducedMotion = (value: "reduce" | "") =>
  cdp().send("Emulation.setEmulatedMedia", {
    features: [{ name: "prefers-reduced-motion", value }],
  });

it("walks a card to its new stage from wherever it is on screen", async () => {
  const stay = factoryCard({ id: "FF-002", column: "backlog", title: "Parado" });
  const parked = factoryCard({ id: "FF-003", column: "blocked" });
  const moving = (column: FactoryCard["column"]) => boardOf(factoryCard({ column }), stay, parked);
  await using screen = await render(<FactoryBoardView board={moving("build")} />);

  for (const name of [
    "Backlog (1)",
    "Pronto (0)",
    "Construção (1)",
    "QA (0)",
    "Revisão (0)",
    "Concluído (0)",
    "Bloqueado (1)",
  ]) {
    await expect.element(screen.getByRole("region", { name, exact: true })).toBeInTheDocument();
  }
  for (const [name, id] of [
    ["Construção (1)", "FF-001"],
    ["Bloqueado (1)", "FF-003"],
  ] as const) {
    const region = screen.getByRole("region", { name, exact: true }).element();
    expect(region.querySelector("h3")!.getBoundingClientRect().bottom).toBeLessThanOrEqual(
      cardButton(id).getBoundingClientRect().top,
    );
  }
  const status = screen.getByRole("status");
  expect(status.element().textContent).toBe("");
  const hint = screen.getByText("Quando um card mudar de etapa, ele passa por aqui.");
  await expect.element(hint).toBeVisible();
  const node = cardButton("FF-001");
  expect(node.getAnimations()).toEqual([]);
  node.focus();

  await screen.rerender(<FactoryBoardView board={moving("qa")} />);
  await expect.element(status).toHaveTextContent("FF-001 passou para QA.");
  await expect.element(hint).not.toBeInTheDocument();
  expect(cardButton("FF-001")).toBe(node);
  expect(document.activeElement).toBe(node);
  expect(node.textContent).toContain("Etapa: QA");
  expect(node.getAnimations()).toHaveLength(1);
  expect(cardButton("FF-002").getAnimations()).toEqual([]);

  const midway = freeze("FF-001", 500);
  await screen.rerender(<FactoryBoardView board={moving("review")} />);
  const resumed = freeze("FF-001", 0);
  expect(resumed.x).toBeCloseTo(midway.x, 0);
  expect(resumed.y).toBeCloseTo(midway.y, 0);
  expect(resumed.width).toBeCloseTo(midway.width, 0);

  // A reading that leaves the destination alone keeps the running animation.
  const [running] = node.getAnimations();
  await screen.rerender(<FactoryBoardView board={moving("review")} />);
  expect(node.getAnimations()).toEqual([running]);

  await userEvent.keyboard("{Enter}");
  await expect.element(page.getByRole("dialog")).toBeVisible();
});

it("goes straight to and from Bloqueado, and only places cards when it should not animate", async () => {
  await using _media = {
    [Symbol.asyncDispose]: async () => void (await setReducedMotion("")),
  };
  const others = (column: FactoryCard["column"]) =>
    Array.from({ length: 12 }, (_, index) => factoryCard({ id: `FF-${100 + index}`, column }));
  const moving = (column: FactoryCard["column"], rest: FactoryCard["column"] = "backlog") =>
    boardOf(factoryCard({ column }), ...others(rest));
  await using screen = await render(<FactoryBoardView board={moving("build")} />);
  const status = screen.getByRole("status");
  const animations = () =>
    screen.container.querySelector("[data-board-scroll]")!.getAnimations({ subtree: true });

  for (const column of ["blocked", "build"] as const) {
    await screen.rerender(<FactoryBoardView board={moving(column)} />);
    expect(cardButton("FF-001").getAnimations()).toHaveLength(1);
    expect(movingGates()).toEqual([]);
  }
  await screen.rerender(<FactoryBoardView board={moving("qa")} />);
  expect(movingGates()).toEqual(["2"]);

  {
    let visibility: DocumentVisibilityState = "hidden";
    using _visibility = vi
      .spyOn(document, "visibilityState", "get")
      .mockImplementation(() => visibility);
    await act(() => void document.dispatchEvent(new Event("visibilitychange")));
    expect(animations()).toEqual([]);
    await screen.rerender(<FactoryBoardView board={moving("review")} />);
    expect(animations()).toEqual([]);
    await expect.element(status).toHaveTextContent("FF-001 passou para Revisão.");
    visibility = "visible";
    await act(() => void document.dispatchEvent(new Event("visibilitychange")));
  }

  await screen.rerender(<FactoryBoardView board={moving("done", "ready")} />);
  expect(animations()).toEqual([]);
  await expect.element(status).toHaveTextContent("13 cards mudaram de etapa.");

  await screen.rerender(<FactoryBoardView board={moving("qa", "ready")} />);
  expect(cardButton("FF-001").getAnimations()).toHaveLength(1);
  await setReducedMotion("reduce");
  await vi.waitFor(() => expect(animations()).toEqual([]));
  await screen.rerender(<FactoryBoardView board={moving("blocked", "ready")} />);
  await expect.element(status).toHaveTextContent("FF-001 parou em Bloqueado.");
  expect(animations()).toEqual([]);
});

it("scrolls the line inside its own area on a narrow screen", async () => {
  await page.viewport(390, 800);
  await using screen = await render(<FactoryBoardView board={boardOf(factoryCard())} />);

  const area = screen.container.querySelector<HTMLElement>("[data-board-scroll]")!;
  expect(area.scrollWidth).toBeGreaterThan(area.clientWidth);
  expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(window.innerWidth);
});
