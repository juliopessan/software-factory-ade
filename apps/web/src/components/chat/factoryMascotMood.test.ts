import { describe, expect, it } from "vite-plus/test";

import {
  isMascotConnectionLost,
  mascotMoodAt,
  nextMascotMoodChangeAt,
  pokeMascot,
  type MascotFacts,
} from "./factoryMascotMood";

const rested: MascotFacts = {
  lastActivityAt: 0,
  lastTypedAt: null,
  happyUntil: 0,
  irritatedUntil: 0,
  pokes: [],
  disconnectedSince: null,
};

const poked = (times: readonly number[]) => times.reduce(pokeMascot, rested);

describe("factoryMascotMood", () => {
  it.each([
    ["calm", {}, 44_999],
    ["impatient", {}, 45_000],
    ["impatient", {}, 119_999],
    ["asleep", {}, 120_000],
    ["attentive", { lastTypedAt: 200_000 }, 202_499],
    ["calm", { lastActivityAt: 200_000, lastTypedAt: 200_000 }, 202_500],
    ["happy", { happyUntil: 2_500, lastTypedAt: 0 }, 2_499],
    ["calm", { happyUntil: 2_500 }, 2_500],
    ["calm", { disconnectedSince: 0 }, 1_499],
    ["nervous", { disconnectedSince: 0, happyUntil: 9_000 }, 1_500],
    ["irritated", { disconnectedSince: 0, irritatedUntil: 9_000 }, 8_999],
  ] as const)("is %s given %o at %i", (mood, facts, now) => {
    expect(mascotMoodAt({ ...rested, ...facts }, now)).toBe(mood);
  });

  it.each([
    [false, "connected", 2, false],
    [false, "connecting", 1, false],
    [true, "connecting", 2, false],
    [false, "offline", 0, false],
    [true, "offline", 1, false],
    [false, "backoff", 0, false],
    [true, "backoff", 1, false],
    [false, "blocked", 0, false],
    [true, "blocked", 1, false],
    [false, "available", 1, false],
    [false, "available", 0, true],
    [true, "available", 1, true],
  ] as const)(
    "reports a lost connection as %s when %s at generation %i, unsupported %s",
    (lost, phase, generation, unsupported) => {
      expect(isMascotConnectionLost({ phase, generation }, unsupported)).toBe(lost);
    },
  );

  it("is irritated by four pokes in the window, without extending it", () => {
    const irritated = poked([0, 1_000, 2_000, 3_000]);
    expect(irritated.irritatedUntil).toBe(9_000);
    expect(pokeMascot(irritated, 5_000)).toBe(irritated);
  });

  it("ignores pokes that are spread out", () => {
    expect(poked([0, 1_100, 2_200, 3_300]).irritatedUntil).toBe(0);
  });

  it("names the next instant the mood can change", () => {
    const typed = { ...rested, lastTypedAt: 0 };
    expect(nextMascotMoodChangeAt(typed, 0)).toBe(2_500);
    expect(nextMascotMoodChangeAt(typed, 2_500)).toBe(45_000);
    expect(nextMascotMoodChangeAt(typed, 45_000)).toBe(120_000);
    expect(nextMascotMoodChangeAt(typed, 120_000)).toBeNull();
  });
});
