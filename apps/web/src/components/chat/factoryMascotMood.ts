import type { SupervisorConnectionState } from "@t3tools/client-runtime/connection";

export type MascotMood =
  | "calm"
  | "attentive"
  | "happy"
  | "impatient"
  | "nervous"
  | "irritated"
  | "asleep";

/** What happened to the mascot, as epoch milliseconds. */
export interface MascotFacts {
  readonly lastActivityAt: number;
  readonly lastTypedAt: number | null;
  readonly happyUntil: number;
  readonly irritatedUntil: number;
  readonly pokes: readonly number[];
  readonly disconnectedSince: number | null;
}

const ATTENTIVE_MS = 2_500;
const NERVOUS_AFTER_MS = 1_500;
const IMPATIENT_AFTER_MS = 45_000;
const ASLEEP_AFTER_MS = 120_000;
const POKE_WINDOW_MS = 3_000;
const POKES_TO_IRRITATE = 4;
const IRRITATED_MS = 6_000;

export function mascotMoodAt(facts: MascotFacts, now: number): MascotMood {
  if (now < facts.irritatedUntil) return "irritated";
  if (facts.disconnectedSince !== null && now - facts.disconnectedSince >= NERVOUS_AFTER_MS) {
    return "nervous";
  }
  if (now < facts.happyUntil) return "happy";
  if (facts.lastTypedAt !== null && now - facts.lastTypedAt < ATTENTIVE_MS) return "attentive";
  const idle = now - facts.lastActivityAt;
  if (idle >= ASLEEP_AFTER_MS) return "asleep";
  return idle >= IMPATIENT_AFTER_MS ? "impatient" : "calm";
}

/** The next instant at which the mood can change without any new fact. */
export function nextMascotMoodChangeAt(facts: MascotFacts, now: number): number | null {
  const upcoming = [
    facts.irritatedUntil,
    facts.happyUntil,
    facts.disconnectedSince === null ? null : facts.disconnectedSince + NERVOUS_AFTER_MS,
    facts.lastTypedAt === null ? null : facts.lastTypedAt + ATTENTIVE_MS,
    facts.lastActivityAt + IMPATIENT_AFTER_MS,
    facts.lastActivityAt + ASLEEP_AFTER_MS,
  ].filter((at) => at !== null && at > now) as number[];
  return upcoming.length === 0 ? null : Math.min(...upcoming);
}

export function pokeMascot(facts: MascotFacts, now: number): MascotFacts {
  if (now < facts.irritatedUntil) return facts;
  const pokes = [...facts.pokes.filter((at) => now - at <= POKE_WINDOW_MS), now];
  return pokes.length < POKES_TO_IRRITATE
    ? { ...facts, pokes }
    : { ...facts, pokes: [], irritatedUntil: now + IRRITATED_MS };
}

/** Lost means an earlier session is gone; a first connection that is slow or fails is not. */
export function isMascotConnectionLost(
  { phase, generation }: Pick<SupervisorConnectionState, "phase" | "generation">,
  unsupported: boolean,
): boolean {
  switch (phase) {
    case "connected":
      return false;
    // An attempt already carries the generation it would establish.
    case "connecting":
      return generation > 1;
    case "available":
      return unsupported && generation > 0;
    case "offline":
    case "backoff":
    case "blocked":
      return generation > 0;
  }
}
