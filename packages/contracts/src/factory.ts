import * as Schema from "effect/Schema";

import { ProjectId } from "./baseSchemas.ts";

export const FactoryColumn = Schema.Literals([
  "backlog",
  "ready",
  "build",
  "qa",
  "review",
  "blocked",
  "done",
]);
export type FactoryColumn = typeof FactoryColumn.Type;

export const FactoryGateState = Schema.Literals(["pending", "suspended", "approved", "refused"]);
export type FactoryGateState = typeof FactoryGateState.Type;

export const FactoryEvidenceStatus = Schema.Literals(["PASS", "FAIL", "NOT_RUN"]);
export type FactoryEvidenceStatus = typeof FactoryEvidenceStatus.Type;

export const FactoryEvidence = Schema.Struct({
  check: Schema.String,
  kind: Schema.String,
  note: Schema.String,
  ref: Schema.String,
  by: Schema.String,
  ts: Schema.String,
  /** The status as recorded; `stale` says it no longer proves the current code. */
  status: FactoryEvidenceStatus,
  stale: Schema.Boolean,
  /** The entry that counts for its check, by `effective()` in factory.py; the rest is history. */
  current: Schema.Boolean,
});
export type FactoryEvidence = typeof FactoryEvidence.Type;

export const FactoryDelivery = Schema.Struct({
  kind: Schema.String,
  url: Schema.String,
  ts: Schema.String,
  current: Schema.Boolean,
});
export type FactoryDelivery = typeof FactoryDelivery.Type;

export const FactoryFollowup = Schema.Struct({
  /** 1-based position in the card's full follow-up list. */
  n: Schema.Int,
  text: Schema.String,
  status: Schema.Literals(["open", "done"]),
});
export type FactoryFollowup = typeof FactoryFollowup.Type;

export const FactoryCard = Schema.Struct({
  id: Schema.String,
  title: Schema.String,
  request: Schema.String,
  criteria: Schema.Array(Schema.String),
  column: FactoryColumn,
  slices: Schema.Array(Schema.Struct({ owner: Schema.String, paths: Schema.Array(Schema.String) })),
  gates: Schema.Struct({
    implementation: FactoryGateState,
    merge: FactoryGateState,
    release: FactoryGateState,
  }),
  evidence: Schema.Array(FactoryEvidence),
  deliveries: Schema.Array(FactoryDelivery),
  followups: Schema.Array(FactoryFollowup),
  attempts: Schema.Int,
  /** Agents started for the card. Null when the card predates the rule; absent from an older server. */
  budget: Schema.optionalKey(
    Schema.NullOr(Schema.Struct({ limit: Schema.Int, used: Schema.Int, inferred: Schema.Int })),
  ),
  blockedReason: Schema.NullOr(Schema.String),
  outcome: Schema.NullOr(Schema.String),
  createdAt: Schema.String,
});
export type FactoryCard = typeof FactoryCard.Type;

export const FactoryUnreadableCard = Schema.Struct({
  fileName: Schema.String,
  reason: Schema.Literals(["invalid-json", "invalid-card", "invalid-id", "not-allowed"]),
});
export type FactoryUnreadableCard = typeof FactoryUnreadableCard.Type;

export const FactoryBoard = Schema.Union([
  Schema.Struct({ state: Schema.Literal("absent") }),
  /** Recoverable: the subscription stays open and emits again once the board can be read. */
  Schema.Struct({
    state: Schema.Literal("error"),
    reason: Schema.Literals(["path-refused", "read-failed"]),
  }),
  Schema.Struct({
    state: Schema.Literal("ready"),
    cards: Schema.Array(FactoryCard),
    unreadable: Schema.Array(FactoryUnreadableCard),
    /** Card files left unread because the board passed the read limits. */
    omitted: Schema.Int,
  }),
]);
export type FactoryBoard = typeof FactoryBoard.Type;

export const FactoryBoardSubscribeInput = Schema.Struct({
  projectId: ProjectId,
});
export type FactoryBoardSubscribeInput = typeof FactoryBoardSubscribeInput.Type;

export class FactoryBoardError extends Schema.TaggedError<FactoryBoardError>()(
  "FactoryBoardError",
  {
    reason: Schema.Literals(["project-not-found", "read-failed"]),
    message: Schema.String,
  },
) {}
