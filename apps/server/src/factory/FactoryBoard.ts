// @effect-diagnostics nodeBuiltinImport:off - the watcher has to be installed synchronously
// before the folder is read, which the FileSystem watch stream does not promise.
import * as NodeFS from "node:fs";

import {
  FactoryBoardError,
  FactoryColumn,
  FactoryEvidenceStatus,
  FactoryGateState,
  type FactoryBoard as Board,
  type FactoryCard,
  type FactoryUnreadableCard,
  type ProjectId,
} from "@t3tools/contracts";
import * as Context from "effect/Context";
import * as Effect from "effect/Effect";
import * as Exit from "effect/Exit";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Path from "effect/Path";
import type * as PlatformError from "effect/PlatformError";
import * as Queue from "effect/Queue";
import * as Schema from "effect/Schema";
import * as Stream from "effect/Stream";

import { readThemeFileGuarded as readFileGuarded } from "../environmentTheme.ts";
import * as ProjectStore from "../orchestration-v2/ProjectStore.ts";

const MAX_CARD_BYTES = 1024 * 1024;
const MAX_CARD_FILES = 500;
const MAX_TOTAL_BYTES = 8 * 1024 * 1024;
// Same as CARD_ID_RE in factory/factory.py.
const CARD_FILE_NAME = /^FF-\d{3,}\.json$/;

// Mirrors `effective()` in factory/factory.py.
const VERIFIER_ROLES = new Set(["qa", "security", "client-agent", "pr-review"]);

const Text = Schema.optional(Schema.String);
const NullableText = Schema.optional(Schema.NullOr(Schema.String));
const Index = Schema.optional(Schema.Int);
const Gate = Schema.optional(FactoryGateState);

/** The card as factory.py writes it. */
const CardFile = Schema.Struct({
  id: Schema.String,
  title: Schema.String,
  column: FactoryColumn,
  request: Text,
  criteria: Schema.optional(Schema.Array(Schema.String)),
  slices: Schema.optional(
    Schema.Array(Schema.Struct({ owner: Schema.String, paths: Schema.Array(Schema.String) })),
  ),
  gates: Schema.optional(Schema.Struct({ implementation: Gate, merge: Gate, release: Gate })),
  evidence: Schema.optional(
    Schema.Array(
      Schema.Struct({
        check: Schema.String,
        status: FactoryEvidenceStatus,
        by: Schema.String,
        kind: Text,
        note: Text,
        ref: Text,
        ts: Text,
        column: NullableText,
      }),
    ),
  ),
  delivery: Schema.optional(
    Schema.Array(Schema.Struct({ kind: Schema.String, url: Schema.String, ts: Text })),
  ),
  followups: Schema.optional(
    Schema.Array(Schema.Struct({ text: Schema.String, status: Schema.Literals(["open", "done"]) })),
  ),
  evidence_since: Index,
  qa_since: Index,
  delivery_since: Index,
  attempts: Index,
  budget: Schema.optional(
    Schema.NullOr(
      Schema.Struct({
        limit: Schema.Int,
        agents: Schema.Array(Schema.Struct({ inferred: Schema.optional(Schema.Boolean) })),
      }),
    ),
  ),
  blocked_reason: NullableText,
  outcome: NullableText,
  created: Text,
});

const decodeJson = Schema.decodeUnknownExit(Schema.fromJsonString(Schema.Unknown));
const decodeCard = Schema.decodeUnknownExit(CardFile);

// Python's casefold, one character at a time so that no Greek sigma depends on its neighbours.
// The dotless i folds to itself, and Cherokee folds to upper case.
const foldCase = (char: string) => {
  if (char === "ı") return char;
  if (/\p{Script=Cherokee}/u.test(char)) return char.toUpperCase();
  return char.toLowerCase().toUpperCase().toLowerCase();
};

// Same as `slug` in factory/factory.py.
const checkKey = (check: string) =>
  Array.from(check.normalize("NFKC"), foldCase)
    .join("")
    .replace(/[^\p{L}\p{N}]+/gu, "-")
    .replace(/^-|-$/g, "");

const isProductTest = (check: string) => {
  const key = checkKey(check);
  return key.includes("product") && key.includes("test");
};

type EvidenceEntry = NonNullable<(typeof CardFile.Type)["evidence"]>[number];

/** The evidence that counts for each check, as `effective()` picks it. */
const currentIndexes = (
  evidence: ReadonlyArray<EvidenceEntry>,
  expired: (entry: EvidenceEntry, index: number) => boolean,
) => {
  const latest = new Map<string, number>();
  evidence.forEach((entry, index) => {
    const key = checkKey(entry.check);
    const previous = evidence[latest.get(key) ?? -1];
    if (previous?.status === "FAIL") {
      const chief = entry.by === "chief-of-staff";
      if (!chief && (entry.by !== previous.by || entry.status === "NOT_RUN")) return;
      // A verification recorded outside qa/review never saw the delivered code.
      const verifier = isProductTest(entry.check) || VERIFIER_ROLES.has(entry.by);
      const seenInQa = entry.column === "qa" || entry.column === "review";
      const unproven = entry.column != null || expired(entry, index);
      if (entry.status !== "FAIL" && verifier && !seenInQa && unproven) return;
    }
    latest.set(key, index);
  });
  return new Set(latest.values());
};

const toCard = (file: typeof CardFile.Type): FactoryCard => {
  const evidenceSince = file.evidence_since ?? 0;
  const qaSince = file.qa_since ?? 0;
  const deliverySince = file.delivery_since ?? 0;
  const expired = (entry: EvidenceEntry, index: number) => {
    const product = isProductTest(entry.check);
    const previousRound = index < evidenceSince && (entry.by !== "integrations" || product);
    const beforeQa = index < qaSince && (product || VERIFIER_ROLES.has(entry.by));
    return previousRound || beforeQa;
  };
  const current = currentIndexes(file.evidence ?? [], expired);
  return {
    id: file.id,
    title: file.title,
    request: file.request ?? "",
    criteria: file.criteria ?? [],
    column: file.column,
    slices: file.slices ?? [],
    gates: {
      implementation: file.gates?.implementation ?? "pending",
      merge: file.gates?.merge ?? "pending",
      release: file.gates?.release ?? "pending",
    },
    evidence: (file.evidence ?? []).map((entry, index) => ({
      check: entry.check,
      kind: entry.kind ?? "read",
      note: entry.note ?? "",
      ref: entry.ref ?? "",
      by: entry.by,
      ts: entry.ts ?? "",
      status: entry.status,
      stale: entry.status === "PASS" && expired(entry, index),
      current: current.has(index),
    })),
    deliveries: (file.delivery ?? []).map((entry, index) => ({
      kind: entry.kind,
      url: entry.url,
      ts: entry.ts ?? "",
      current: index >= deliverySince,
    })),
    followups: (file.followups ?? []).map((entry, index) => ({
      n: index + 1,
      text: entry.text,
      status: entry.status,
    })),
    attempts: file.attempts ?? 0,
    budget: file.budget
      ? {
          limit: file.budget.limit,
          used: file.budget.agents.length,
          inferred: file.budget.agents.filter((agent) => agent.inferred).length,
        }
      : null,
    blockedReason: file.blocked_reason ?? null,
    outcome: file.outcome ?? null,
    createdAt: file.created ?? "",
  };
};

const readCard = (filePath: string, fileName: string): FactoryCard | FactoryUnreadableCard => {
  const raw = readFileGuarded(filePath, MAX_CARD_BYTES);
  if (raw === null) return { fileName, reason: "not-allowed" };
  const json = decodeJson(raw);
  if (Exit.isFailure(json)) return { fileName, reason: "invalid-json" };
  const card = decodeCard(json.value);
  if (Exit.isFailure(card)) return { fileName, reason: "invalid-card" };
  if (`${card.value.id}.json` !== fileName) return { fileName, reason: "invalid-id" };
  return toCard(card.value);
};

const isDirectory = (directory: string) => {
  try {
    return NodeFS.lstatSync(directory).isDirectory();
  } catch {
    return false;
  }
};

/** Bytes a read would cost; 0 for what `readCard` refuses without reading. */
const readCost = (filePath: string) => {
  try {
    const info = NodeFS.lstatSync(filePath);
    return info.isFile() && info.size <= MAX_CARD_BYTES ? info.size : 0;
  } catch {
    return 0;
  }
};

const cardNumber = (fileName: string) => Number(fileName.slice(3, -".json".length));

/** Reads newest first, so the limits leave out the oldest cards. */
const readCards = (path: Path.Path, directory: string, entries: ReadonlyArray<string>): Board => {
  const files = entries.filter((name) => name.endsWith(".json"));
  const ordered = [
    ...files
      .filter((name) => CARD_FILE_NAME.test(name))
      .toSorted((a, b) => cardNumber(b) - cardNumber(a)),
    ...files.filter((name) => !CARD_FILE_NAME.test(name)).toSorted(),
  ];
  const cards: Array<FactoryCard> = [];
  const unreadable: Array<FactoryUnreadableCard> = [];
  let taken = 0;
  let bytes = 0;
  for (const fileName of ordered.slice(0, MAX_CARD_FILES)) {
    if (!CARD_FILE_NAME.test(fileName)) {
      unreadable.push({ fileName, reason: "invalid-id" });
    } else {
      const filePath = path.join(directory, fileName);
      const cost = readCost(filePath);
      if (bytes + cost > MAX_TOTAL_BYTES) break;
      bytes += cost;
      const card = readCard(filePath, fileName);
      if ("reason" in card) unreadable.push(card);
      else cards.push(card);
    }
    taken += 1;
  }
  return {
    state: "ready",
    cards: cards.toReversed(),
    unreadable: unreadable.toSorted((a, b) => (a.fileName < b.fileName ? -1 : 1)),
    omitted: ordered.length - taken,
  };
};

export class FactoryBoard extends Context.Service<
  FactoryBoard,
  {
    /** The project's board, then a new value each time the files change it. Never writes. */
    readonly stream: (projectId: ProjectId) => Stream.Stream<Board, FactoryBoardError>;
  }
>()("t3/factory/FactoryBoard") {}

const make = Effect.gen(function* () {
  // The bare registry row: ProjectService would enrich it, which starts git.
  const projects = yield* ProjectStore.ProjectStoreV2;
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;

  const readFailed = () =>
    new FactoryBoardError({ reason: "read-failed", message: "Could not read the Factory board." });

  /** None when nothing is there. */
  const found = <A>(effect: Effect.Effect<A, PlatformError.PlatformError>) =>
    effect.pipe(
      Effect.asSome,
      Effect.catchTags({
        PlatformError: (error) =>
          error.reason._tag === "NotFound"
            ? Effect.succeed(Option.none<A>())
            : Effect.fail(readFailed()),
      }),
    );

  const readBoard = Effect.fn("FactoryBoard.read")(function* (root: Option.Option<string>) {
    const absent: Board = { state: "absent" };
    if (Option.isNone(root)) return absent;
    const directory = path.join(root.value, "factory", "cards");
    const real = yield* found(fs.realPath(directory));
    if (Option.isNone(real)) return absent;
    if (real.value !== directory) {
      const refused: Board = { state: "error", reason: "path-refused" };
      return refused;
    }
    const entries = yield* found(fs.readDirectory(directory));
    if (Option.isNone(entries)) return absent;
    return readCards(path, directory, entries.value);
  });

  const stream: FactoryBoard["Service"]["stream"] = (projectId) =>
    Stream.unwrap(
      Effect.gen(function* () {
        const project = yield* projects.get(projectId).pipe(Effect.mapError(readFailed));
        if (Option.isNone(project)) {
          return yield* new FactoryBoardError({
            reason: "project-not-found",
            message: "Project not found.",
          });
        }
        const { workspaceRoot } = project.value;
        const changes = yield* Queue.sliding<void>(1);
        const signal = () => {
          Queue.offerUnsafe(changes, undefined);
        };
        let watchers: Array<NodeFS.FSWatcher> = [];
        let settled = false;
        const close = () => {
          for (const watcher of watchers) watcher.close();
          watchers = [];
        };
        yield* Effect.addFinalizer(() => Effect.sync(close));

        // Parents first: a folder that appears meanwhile signals through its parent.
        // False when something could not be watched and only a retry will notice changes.
        const watch = (root: string) => {
          const next: Array<NodeFS.FSWatcher> = [];
          let complete = true;
          try {
            // Each folder with the only entry in it that can change the cards; null for any.
            for (const [directory, child] of [
              [root, "factory"],
              [path.join(root, "factory"), "cards"],
              [path.join(root, "factory", "cards"), null],
            ] as const) {
              if (!isDirectory(directory)) break;
              // Moving or removing a watched folder is reported under its own name.
              const self = path.basename(directory);
              const onChange = (_event: string, name: string | null) => {
                if (child === null || name === null || name === child || name === self) signal();
              };
              next.push(NodeFS.watch(directory, onChange).on("error", signal));
            }
          } catch {
            complete = false;
          }
          close();
          watchers = next;
          return complete && next.length > 0;
        };

        // Watchers are re-installed before every read, so no change falls between the two.
        const refresh = Effect.gen(function* () {
          settled = false;
          const root = yield* found(fs.realPath(workspaceRoot));
          let watching = false;
          if (Option.isSome(root)) watching = watch(root.value);
          else close();
          const board = yield* readBoard(root);
          settled = watching && board.state !== "error";
          return board;
        }).pipe(Effect.orElseSucceed((): Board => ({ state: "error", reason: "read-failed" })));

        return Stream.merge(
          // The first tick is immediate; later ones retry what the watchers cannot signal.
          Stream.tick("2 seconds").pipe(Stream.filter(() => !settled)),
          // Counted from the first event, so constant writes cannot postpone the read.
          Stream.fromQueue(changes).pipe(Stream.groupedWithin(1024, "250 millis")),
        ).pipe(
          Stream.mapEffect(() => refresh),
          Stream.changes,
        );
      }),
    );

  return FactoryBoard.of({ stream });
});

export const layer = Layer.effect(FactoryBoard, make);
