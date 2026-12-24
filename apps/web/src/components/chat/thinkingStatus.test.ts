import type { OrchestrationV2ProjectedTurnItem } from "@t3tools/contracts";
import * as DateTime from "effect/DateTime";
import { describe, expect, it } from "vite-plus/test";

import type { WorkLogEntry } from "../../session-logic";
import { THINKING_VERBS, thinkingVerbAt, thoughtLabel } from "./thinkingStatus";

const START = "2026-01-01T00:00:00.000Z";
const startMs = Date.parse(START);

function thought(elapsedMs: number | null): WorkLogEntry {
  return {
    id: "thought",
    createdAt: START,
    label: "Thinking",
    tone: "thinking",
    itemType: "reasoning",
    projectedItem: {
      item: {
        type: "reasoning",
        startedAt: DateTime.makeUnsafe(startMs),
        completedAt: elapsedMs === null ? null : DateTime.makeUnsafe(startMs + elapsedMs),
      },
    } as OrchestrationV2ProjectedTurnItem,
  };
}

describe("thinkingVerbAt", () => {
  it("holds a verb for four seconds and visits every verb before repeating", () => {
    const at = (seconds: number) => thinkingVerbAt(START, startMs + seconds * 1_000);
    expect(at(3)).toBe(at(0));
    expect(new Set(THINKING_VERBS.map((_, index) => at(index * 4))).size).toBe(
      THINKING_VERBS.length,
    );
    expect(at(THINKING_VERBS.length * 4)).toBe(at(0));
  });

  it.each([null, "not a date"])("still names a verb when the start is %s", (startedAt) => {
    expect(THINKING_VERBS).toContain(thinkingVerbAt(startedAt, startMs));
  });
});

describe("thoughtLabel", () => {
  it.each([
    { name: "one timed thought", entries: [thought(8_000)], expected: "Pensou por 8s" },
    {
      name: "several timed thoughts",
      entries: [thought(8_000), thought(4_000)],
      expected: "Pensou por 12s (×2)",
    },
    { name: "a thought with a single timestamp", entries: [thought(0)], expected: "Pensou" },
    { name: "a thought that never completed", entries: [thought(null)], expected: "Pensou" },
    {
      name: "a partly timed group",
      entries: [thought(8_000), thought(null)],
      expected: "Pensou (×2)",
    },
  ])("labels $name", ({ entries, expected }) => {
    expect(thoughtLabel(entries)).toBe(expected);
  });
});
