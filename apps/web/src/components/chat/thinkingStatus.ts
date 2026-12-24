import { formatDuration } from "@t3tools/shared/orchestrationTiming";
import * as DateTime from "effect/DateTime";

import type { WorkLogEntry } from "../../session-logic";

export const THINKING_LABEL = "Pensando";
export const THOUGHT_LABEL = "Pensou";

export const THINKING_VERBS = [
  "Lendo a spec…",
  "Fatiando o card…",
  "Medindo duas vezes…",
  "Conferindo a trilha…",
  "Afiando as ferramentas…",
  "Discutindo com o QA…",
  "Apertando os parafusos…",
  "Alinhando as fatias…",
] as const;

const VERB_INTERVAL_MS = 4_000;

/** Derived from the clock so the label and its shimmer copy always show the same verb. */
export function thinkingVerbAt(startedAt: string | null, nowMs: number): string {
  const parsed = startedAt === null ? Number.NaN : Date.parse(startedAt);
  const startMs = Number.isFinite(parsed) ? parsed : 0;
  const first = Math.floor(startMs / 1_000);
  const step = Math.floor(Math.max(0, nowMs - startMs) / VERB_INTERVAL_MS);
  return THINKING_VERBS[(first + step) % THINKING_VERBS.length]!;
}

/** Null when the provider recorded no usable span, such as thoughts replayed with a single timestamp. */
export function thoughtDurationMs(entry: WorkLogEntry): number | null {
  const item = entry.projectedItem?.item;
  if (item?.type !== "reasoning" || item.startedAt === null || item.completedAt === null) {
    return null;
  }
  const elapsed = DateTime.toEpochMillis(item.completedAt) - DateTime.toEpochMillis(item.startedAt);
  return elapsed > 0 ? elapsed : null;
}

export function thoughtLabel(entries: ReadonlyArray<WorkLogEntry>): string {
  const durations = entries.map(thoughtDurationMs);
  // A partial sum would understate the time, so show one only when every thought has a span.
  const total = durations.every((duration) => duration !== null)
    ? durations.reduce((sum, duration) => sum + duration, 0)
    : 0;
  const count = entries.length > 1 ? ` (×${entries.length})` : "";
  return `${THOUGHT_LABEL}${total > 0 ? ` por ${formatDuration(total)}` : ""}${count}`;
}
