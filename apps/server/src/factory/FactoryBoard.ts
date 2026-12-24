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
import * as Duration from "effect/Duration";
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
import * as ProjectService from "../project/ProjectService.ts";

const MAX_CARD_BYTES = 1024 * 1024;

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
  blocked_reason: NullableText,
  outcome: NullableText,
  created: Text,
});

const decodeJson = Schema.decodeUnknownExit(Schema.fromJsonString(Schema.Unknown));
const decodeCard = Schema.decodeUnknownExit(CardFile);

const isProductTest = (check: string) => {
  const key = check
    .normalize("NFKC")
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, "-");
  return key.includes("product") && key.includes("test");
};

const toCard = (file: typeof CardFile.Type): FactoryCard => {
  const evidenceSince = file.evidence_since ?? 0;
  const qaSince = file.qa_since ?? 0;
  const deliverySince = file.delivery_since ?? 0;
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
    evidence: (file.evidence ?? []).map((entry, index) => {
      const product = isProductTest(entry.check);
      const previousRound = index < evidenceSince && (entry.by !== "integrations" || product);
      const beforeQa = index < qaSince && (product || VERIFIER_ROLES.has(entry.by));
      return {
        check: entry.check,
        kind: entry.kind ?? "read",
        note: entry.note ?? "",
        ref: entry.ref ?? "",
        by: entry.by,
        ts: entry.ts ?? "",
        status: entry.status,
        stale: entry.status === "PASS" && (previousRound || beforeQa),
      };
    }),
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
  return toCard(card.value);
};

const isDirectory = (directory: string) => {
  try {
    return NodeFS.lstatSync(directory).isDirectory();
  } catch {
    return false;
  }
};

/** The cards folder, or its closest real ancestor inside the root. Symlinks are not followed. */
const nearestDirectory = (path: Path.Path, root: string) => {
  let directory = root;
  for (const segment of ["factory", "cards"]) {
    const next = path.join(directory, segment);
    if (!isDirectory(next)) break;
    directory = next;
  }
  return directory;
};

export class FactoryBoard extends Context.Service<
  FactoryBoard,
  {
    /** The project's board, then a new value each time the files change it. Never writes. */
    readonly stream: (projectId: ProjectId) => Stream.Stream<Board, FactoryBoardError>;
  }
>()("t3/factory/FactoryBoard") {}

const make = Effect.gen(function* () {
  const projects = yield* ProjectService.ProjectService;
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

  const readBoard = Effect.fn("FactoryBoard.read")(function* (workspaceRoot: string) {
    const absent: Board = { state: "absent" };
    const root = yield* found(fs.realPath(workspaceRoot));
    if (Option.isNone(root)) return absent;
    const directory = path.join(root.value, "factory", "cards");
    const real = yield* found(fs.realPath(directory));
    if (Option.isNone(real)) return absent;
    if (real.value !== directory) {
      return yield* new FactoryBoardError({
        reason: "path-refused",
        message: "factory/cards resolves outside its place in the project.",
      });
    }
    const entries = yield* found(fs.readDirectory(directory));
    if (Option.isNone(entries)) return absent;

    const cards: Array<FactoryCard> = [];
    const unreadable: Array<FactoryUnreadableCard> = [];
    for (const fileName of entries.value.toSorted()) {
      if (!fileName.endsWith(".json")) continue;
      const card = readCard(path.join(directory, fileName), fileName);
      if ("reason" in card) unreadable.push(card);
      else cards.push(card);
    }
    const board: Board = { state: "ready", cards, unreadable };
    return board;
  });

  const stream: FactoryBoard["Service"]["stream"] = (projectId) =>
    Stream.unwrap(
      Effect.gen(function* () {
        const project = yield* projects.getById(projectId).pipe(Effect.mapError(readFailed));
        if (Option.isNone(project)) {
          return yield* new FactoryBoardError({
            reason: "project-not-found",
            message: "Project not found.",
          });
        }
        const { workspaceRoot } = project.value;
        const root = yield* found(fs.realPath(workspaceRoot));
        const changes = yield* Queue.sliding<void>(1);
        const signal = () => {
          Queue.offerUnsafe(changes, undefined);
        };
        let watcher: NodeFS.FSWatcher | undefined;
        yield* Effect.addFinalizer(() => Effect.sync(() => watcher?.close()));

        // Re-installed before every read: a folder that was created or replaced is picked up,
        // and no change can fall between the read and the watch.
        const watch = Effect.try({
          try: () => {
            if (Option.isNone(root)) return;
            for (;;) {
              const directory = nearestDirectory(path, root.value);
              try {
                const next = NodeFS.watch(directory, signal).on("error", signal);
                watcher?.close();
                watcher = next;
              } catch (error) {
                // Removed between the look and the watch: look again.
                if (nearestDirectory(path, root.value) !== directory) continue;
                throw error;
              }
              // A deeper folder may have appeared while the watch was being installed.
              if (nearestDirectory(path, root.value) === directory) return;
            }
          },
          catch: readFailed,
        });
        const refresh = watch.pipe(Effect.andThen(readBoard(workspaceRoot)));

        return Stream.concat(
          Stream.fromEffect(refresh),
          Stream.fromQueue(changes).pipe(
            // A save emits several events, and fs.watch can fire before content is flushed.
            Stream.debounce(Duration.millis(100)),
            Stream.mapEffect(() => refresh),
          ),
        ).pipe(Stream.changes);
      }),
    );

  return FactoryBoard.of({ stream });
});

export const layer = Layer.effect(FactoryBoard, make);
