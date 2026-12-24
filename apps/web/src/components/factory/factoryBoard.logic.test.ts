import type { FactoryCard } from "@t3tools/contracts";
import { describe, expect, it } from "vite-plus/test";

import { factoryCard } from "./factoryBoard.fixtures";
import { buildAttention, evidenceView, factoryViewState } from "./factoryBoard.logic";

const delivery = (kind: string, url: string, current = true) => ({
  kind,
  url,
  current,
  ts: "2026-01-02T00:00:00+00:00",
});

const merge = (
  id: string,
  overrides: Partial<FactoryCard> = {},
  url = `https://github.com/o/r/pull/${id}`,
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
          id: "FF-1",
          column: "done",
          followups: [
            { n: 1, text: "feita", status: "done" },
            { n: 2, text: "aberta", status: "open" },
          ],
        }),
        factoryCard({ id: "FF-2", column: "blocked", blockedReason: "limite" }),
        merge("3"),
        merge("4", { deliveries: [delivery("draft-pr", "http://github.com/o/r/pull/4")] }),
      ],
      unreadable: [{ fileName: "FF-9.json", reason: "invalid-json" }],
    });

    expect(items.map((item) => item.key)).toEqual([
      "merge:3",
      "merge:4",
      "blocked:FF-2",
      "followup:FF-1:2",
      "unreadable:FF-9.json",
    ]);
    expect(items[0]).toMatchObject({ url: "https://github.com/o/r/pull/3" });
    expect(items[1]).toMatchObject({ url: null });
    expect(items[2]).toMatchObject({ prompt: expect.stringMatching(/FF-2.*"limite"/) });
    expect(items[3]).toMatchObject({
      command: "python3 factory/factory.py followup FF-1 --done 2 --by <seu-login>",
    });
  });

  it("leaves out everything that does not wait on the person", () => {
    const items = buildAttention({
      state: "ready",
      cards: [
        merge("1", { column: "qa" }),
        merge("2", {
          gates: { implementation: "approved", merge: "approved", release: "pending" },
        }),
        merge("3", { deliveries: [delivery("pr", "https://x.test/1", false)] }),
        merge("4", { deliveries: [delivery("branch", "https://x.test/1")] }),
        merge("5", { deliveries: [] }),
        factoryCard({
          gates: { implementation: "suspended", merge: "pending", release: "pending" },
        }),
      ],
      unreadable: [],
    });

    expect(items).toEqual([]);
  });

  it("gives no shell command for an id that is not a plain name", () => {
    const [item] = buildAttention({
      state: "ready",
      cards: [
        factoryCard({ id: "FF-1; rm -rf ~", followups: [{ n: 1, text: "x", status: "open" }] }),
      ],
      unreadable: [],
    });

    expect(item).toMatchObject({ command: null });
  });
});

it("reads a stale PASS as NOT_RUN and keeps a stale FAIL", () => {
  const evidence = {
    check: "tests",
    kind: "ci",
    note: "",
    ref: "",
    by: "qa",
    ts: "",
    stale: true,
  };

  expect(evidenceView({ ...evidence, status: "PASS" })).toEqual({
    status: "NOT_RUN",
    note: "vencida: refazer",
  });
  expect(evidenceView({ ...evidence, status: "FAIL" }).status).toBe("FAIL");
});

it("never keeps loading once the subscription failed or the environment is away", () => {
  const input = { hasProject: true, board: null, error: null, connected: true };

  expect(factoryViewState(input).kind).toBe("loading");
  expect(factoryViewState({ ...input, error: "Unknown request tag" }).kind).toBe("error");
  expect(factoryViewState({ ...input, connected: false }).kind).toBe("disconnected");
});
