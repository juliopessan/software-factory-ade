import type { FactoryCard } from "@t3tools/contracts";
import { describe, expect, it } from "vite-plus/test";

import { factoryCard } from "./factoryBoard.fixtures";
import {
  budgetLabel,
  buildAttention,
  columnMoves,
  evidenceView,
  factoryViewState,
  movesNotice,
  pullRequestUrl,
} from "./factoryBoard.logic";
import { COLUMN_LABELS } from "./factoryBadges";

const delivery = (kind: string, url: string, current = true) => ({
  kind,
  url,
  current,
  ts: "2026-01-02T00:00:00+00:00",
});

const merge = (
  id: string,
  overrides: Partial<FactoryCard> = {},
  url = `https://github.com/o/r/pull/${Number(id.slice(3))}`,
) =>
  factoryCard({
    id,
    column: "review",
    gates: { implementation: "approved", merge: "suspended", release: "pending" },
    deliveries: [delivery("pr", url)],
    ...overrides,
  });

describe("buildAttention", () => {
  it("lists merges, then blocked cards, open follow-ups and unreadable files", () => {
    const items = buildAttention({
      state: "ready",
      cards: [
        factoryCard({
          id: "FF-001",
          column: "done",
          followups: [
            { n: 1, text: "feita", status: "done" },
            { n: 2, text: "aberta", status: "open" },
          ],
        }),
        factoryCard({ id: "FF-002", column: "blocked", blockedReason: "limite" }),
        merge("FF-003"),
        merge("FF-004", { deliveries: [delivery("draft-pr", "http://github.com/o/r/pull/4")] }),
      ],
      unreadable: [{ fileName: "FF-9.json", reason: "invalid-json" }],
      omitted: 0,
    });

    expect(items.map((item) => item.key)).toEqual([
      "merge:FF-003",
      "merge:FF-004",
      "blocked:FF-002",
      "followup:FF-001:2",
      "unreadable:FF-9.json",
    ]);
    expect(items[0]).toMatchObject({ url: "https://github.com/o/r/pull/3" });
    expect(items[1]).toMatchObject({ url: null, address: "http://github.com/o/r/pull/4" });
    expect(items[2]).toMatchObject({ prompt: expect.stringMatching(/FF-002.*"limite"/) });
    expect(items[3]).toMatchObject({
      command: "python3 factory/factory.py followup FF-001 --done 2 --by <seu-login>",
    });
  });

  it("lists an unfinished card whose budget ran out, after blocked cards", () => {
    const full = { limit: 12, used: 12, inferred: 0 };
    const items = buildAttention({
      state: "ready",
      cards: [
        factoryCard({ id: "FF-001", column: "build", budget: full }),
        factoryCard({ id: "FF-002", column: "qa", budget: { ...full, used: 11 } }),
        factoryCard({ id: "FF-003", column: "review", budget: full }),
        factoryCard({ id: "FF-004", column: "done", budget: full }),
        factoryCard({ id: "FF-005", column: "blocked", budget: full }),
        factoryCard({ id: "FF-006", column: "qa", budget: null }),
      ],
      unreadable: [],
      omitted: 0,
    });

    expect(items.map((item) => item.key)).toEqual(["blocked:FF-005", "budget:FF-001"]);
    expect(items[1]).toMatchObject({
      used: 12,
      limit: 12,
      prompt: expect.stringMatching(/Libero mais 4 .*FF-001/),
    });
  });

  it("leaves out everything that does not wait on the person", () => {
    const items = buildAttention({
      state: "ready",
      cards: [
        merge("FF-001", { column: "qa" }),
        merge("FF-002", {
          gates: { implementation: "approved", merge: "approved", release: "pending" },
        }),
        merge("FF-003", { deliveries: [delivery("pr", "https://x.test/1", false)] }),
        merge("FF-004", { deliveries: [delivery("branch", "https://x.test/1")] }),
        merge("FF-005", { deliveries: [] }),
        factoryCard({
          gates: { implementation: "suspended", merge: "pending", release: "pending" },
        }),
      ],
      unreadable: [],
      omitted: 0,
    });

    expect(items).toEqual([]);
  });

  it.each(["FF-001; rm -rf ~", "FF-1", "ff-001", "FF-001\n", "X-001"])(
    "gives no text to paste for the id %j",
    (id) => {
      const items = buildAttention({
        state: "ready",
        cards: [
          factoryCard({ id, column: "blocked", followups: [{ n: 1, text: "x", status: "open" }] }),
        ],
        unreadable: [],
        omitted: 0,
      });

      expect(items).toMatchObject([{ prompt: null }, { command: null }]);
    },
  );
});

it("says how much of the budget is spent, and never shows an unmeasured card as zero", () => {
  expect(budgetLabel({ limit: 12, used: 7, inferred: 0 })).toBe("agentes 7 de 12");
  expect(budgetLabel({ limit: 12, used: 7, inferred: 2 })).toBe("agentes 7 de 12 (2 sem registro)");
  expect(budgetLabel(null)).toBe("agentes: não medido");
  expect(budgetLabel(undefined)).toBe("agentes: não medido");
});

it("reads a stale PASS as NOT_RUN outside history and keeps a stale FAIL", () => {
  const evidence = {
    check: "tests",
    kind: "ci",
    note: "",
    ref: "",
    by: "qa",
    ts: "",
    stale: true,
    current: true,
  };

  expect(evidenceView({ ...evidence, status: "PASS" })).toEqual({
    status: "NOT_RUN",
    note: "vencida: refazer",
  });
  expect(evidenceView({ ...evidence, status: "PASS" }, true)).toEqual({
    status: "PASS",
    note: "vencida",
  });
  expect(evidenceView({ ...evidence, status: "FAIL" }).status).toBe("FAIL");
});

it("never keeps loading once the subscription failed or the environment is away", () => {
  const input = { hasProject: true, board: null, error: null, connected: true };

  expect(factoryViewState(input).kind).toBe("loading");
  expect(factoryViewState({ ...input, error: "Unknown request tag" }).kind).toBe("error");
  expect(factoryViewState({ ...input, connected: false }).kind).toBe("disconnected");
});

it.each([
  ["https://github.com/o/r/pull/1", true],
  ["https://github.com/my-org/re.po_1/pull/42/", true],
  ["http://github.com/o/r/pull/1", false],
  ["https://github.com.evil.test/o/r/pull/1", false],
  ["https://evil.test/github.com/o/r/pull/1", false],
  ["https://user@github.com/o/r/pull/1", false],
  ["https://github.com/o/../pull/1", false],
  ["https://github.com/o/./pull/1", false],
  ["https://github.com/o/r/pull/0", false],
  ["https://github.com/o/r/pull/1/files", false],
  ["https://github.com/o/r/pull/1?x=1", false],
  ["https://github.com/o/r/issues/1", false],
  ["javascript:alert(1)", false],
])("links %s as a pull request: %s", (url, linked) => {
  expect(pullRequestUrl(url)).toBe(linked ? url : null);
});

it("warns that shown data may be outdated while the environment is away", () => {
  const input = { hasProject: true, error: null, connected: false };

  for (const board of [
    { state: "ready", cards: [], unreadable: [], omitted: 0 },
    { state: "absent" },
    { state: "error", reason: "read-failed" },
  ] as const) {
    expect(factoryViewState({ ...input, board })).toMatchObject({ offline: true });
    expect(factoryViewState({ ...input, board, connected: true })).toMatchObject({
      offline: false,
    });
  }
});

it("tells a board the server keeps retrying from a failed subscription", () => {
  const input = {
    hasProject: true,
    board: { state: "error", reason: "path-refused" },
    error: null,
    connected: true,
  } as const;

  expect(factoryViewState(input)).toMatchObject({ kind: "error", retrying: true });
  expect(factoryViewState({ ...input, error: "boom" })).toMatchObject({
    kind: "error",
    retrying: false,
  });
});

const at = (n: number, column: FactoryCard["column"], attempts = 0) =>
  factoryCard({ id: `FF-00${n}`, column, attempts });

it.each([
  ["a step forward", [at(1, "build")], [at(1, "qa")], "FF-001 passou para QA."],
  [
    "rework from QA and review",
    [at(1, "qa"), at(2, "review")],
    [at(1, "build", 1), at(2, "build", 2)],
    "FF-001 voltou para Construção: tentativa 1 de 2. FF-002 voltou para Construção: tentativa 2 de 2.",
  ],
  [
    "into and out of blocked",
    [at(1, "qa"), at(2, "blocked")],
    [at(1, "blocked", 3), at(2, "build", 2)],
    "FF-001 parou em Bloqueado. FF-002 passou para Construção.",
  ],
  [
    "more than three",
    [at(1, "backlog"), at(2, "backlog"), at(3, "backlog"), at(4, "backlog")],
    [at(1, "ready"), at(2, "ready"), at(3, "ready"), at(4, "ready")],
    "4 cards mudaram de etapa.",
  ],
  [
    "cards that arrive, leave or stay",
    [at(1, "qa"), at(2, "qa")],
    [at(1, "qa"), at(3, "done")],
    "",
  ],
])("announces %s", (_name, previous, next, notice) => {
  expect(movesNotice(columnMoves(previous, next), COLUMN_LABELS)).toBe(notice);
});
