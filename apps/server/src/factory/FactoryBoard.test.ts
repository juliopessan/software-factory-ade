// @effect-diagnostics nodeBuiltinImport:off - a probe watcher tells when the board's own heard.
import * as NodeFS from "node:fs";

import * as NodeServices from "@effect/platform-node/NodeServices";
import { assert, it } from "@effect/vitest";
import { type FactoryBoard as Board, ProjectId } from "@t3tools/contracts";
import * as Deferred from "effect/Deferred";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Path from "effect/Path";
import * as PlatformError from "effect/PlatformError";
import * as Queue from "effect/Queue";
import * as Schema from "effect/Schema";
import * as Stream from "effect/Stream";
import * as TestClock from "effect/testing/TestClock";

import * as ProjectStore from "../orchestration-v2/ProjectStore.ts";
import * as FactoryBoard from "./FactoryBoard.ts";

const PROJECT_ID = ProjectId.make("project-1");

const encodeJson = Schema.encodeSync(Schema.fromJsonString(Schema.Unknown));

const card = (id: string, extra: Record<string, unknown> = {}) =>
  encodeJson({ id, title: `Card ${id}`, column: "backlog", ...extra });

const cardFiles = (numbers: ReadonlyArray<number>, extra: Record<string, unknown> = {}) =>
  Object.fromEntries(
    numbers.map((n) => {
      const id = `FF-${String(n).padStart(3, "0")}`;
      return [`${id}.json`, card(id, extra)];
    }),
  );

const oneTo = (count: number) => Array.from({ length: count }, (_, index) => index + 1);

const withBoard = <A, E, R>(
  body: (root: string) => Effect.Effect<A, E, R | FactoryBoard.FactoryBoard>,
  fileSystem: (real: FileSystem.FileSystem) => FileSystem.FileSystem = (real) => real,
) =>
  Effect.gen(function* () {
    const fs = yield* FileSystem.FileSystem;
    const root = yield* fs.makeTempDirectoryScoped({ prefix: "factory-board-" });
    // Any other registry method dies, so the board cannot reach enrichment or start a process.
    const projects = Layer.mock(ProjectStore.ProjectStoreV2)({
      get: (projectId) =>
        Effect.succeed(
          projectId === PROJECT_ID
            ? Option.some({ workspaceRoot: root } as ProjectStore.ProjectRow)
            : Option.none(),
        ),
    });
    const layer = FactoryBoard.layer.pipe(
      Layer.provide(projects),
      Layer.provide(Layer.succeed(FileSystem.FileSystem, fileSystem(fs))),
    );
    return yield* body(root).pipe(Effect.provide(layer));
  }).pipe(Effect.scoped, Effect.provide(NodeServices.layer));

const writeCards = Effect.fn("test.writeCards")(function* (
  root: string,
  files: Record<string, string>,
) {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const directory = path.join(root, "factory", "cards");
  yield* fs.makeDirectory(directory, { recursive: true });
  for (const [name, contents] of Object.entries(files)) {
    yield* fs.writeFileString(path.join(directory, name), contents);
  }
  return directory;
});

const currentBoard = Effect.gen(function* () {
  const service = yield* FactoryBoard.FactoryBoard;
  return Option.getOrThrow(yield* Stream.runHead(service.stream(PROJECT_ID)));
});

const ready = (board: Board) => {
  if (board.state !== "ready") throw new Error(`expected a ready board, got ${board.state}`);
  return board;
};

const watchBoard = Effect.gen(function* () {
  const service = yield* FactoryBoard.FactoryBoard;
  const seen = yield* Queue.unbounded<Board>();
  yield* Stream.runForEach(service.stream(PROJECT_ID), (board) => Queue.offer(seen, board)).pipe(
    Effect.forkScoped,
  );
  return seen;
});

it.effect("translates the card file into the board shape", () =>
  withBoard((root) =>
    Effect.gen(function* () {
      yield* writeCards(root, {
        "FF-002.json": card("FF-002", { column: "done" }),
        "FF-001.json": card("FF-001", {
          column: "blocked",
          request: "do it",
          criteria: ["works"],
          slices: [{ owner: "backend", paths: ["a"] }],
          gates: { implementation: "approved", merge: "suspended", release: "pending" },
          followups: [
            { text: "first", status: "done" },
            { text: "second", status: "open" },
          ],
          attempts: 2,
          budget: {
            limit: 12,
            agents: [
              { role: "builder", ts: "2026-01-01T00:00:00+00:00", id: "t1", reported: true },
              { role: "qa", ts: "2026-01-01T00:00:00+00:00", inferred: true, reported: true },
            ],
            added: [],
          },
          blocked_reason: "why",
          outcome: null,
          created: "2026-01-01T00:00:00+00:00",
          issues: [],
        }),
        "notes.txt": "ignored",
      });
      const board = ready(yield* currentBoard);
      assert.deepEqual(
        board.cards.map((entry) => [entry.id, entry.column]),
        [
          ["FF-001", "blocked"],
          ["FF-002", "done"],
        ],
      );
      assert.deepEqual(board.cards[0], {
        id: "FF-001",
        title: "Card FF-001",
        request: "do it",
        criteria: ["works"],
        column: "blocked",
        slices: [{ owner: "backend", paths: ["a"] }],
        gates: { implementation: "approved", merge: "suspended", release: "pending" },
        evidence: [],
        deliveries: [],
        followups: [
          { n: 1, text: "first", status: "done" },
          { n: 2, text: "second", status: "open" },
        ],
        attempts: 2,
        budget: { limit: 12, used: 2, inferred: 1 },
        blockedReason: "why",
        outcome: null,
        createdAt: "2026-01-01T00:00:00+00:00",
      });
      assert.isNull(board.cards[1]!.budget);
      assert.deepEqual(board.unreadable, []);
      assert.equal(board.omitted, 0);
    }),
  ),
);

it.effect("reports a bad card without losing the others", () =>
  withBoard((root) =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const directory = yield* writeCards(root, {
        "FF-001.json": "{ not json",
        "FF-002.json": card("FF-002", { column: "shipped" }),
        "FF-003.json": card("FF-003"),
        "FF-004.json": " ".repeat(1024 * 1024 + 1),
        "FF-006.json": card("FF-007"),
        "a.json": card("a"),
      });
      yield* fs.makeDirectory(path.join(directory, "FF-005.json"));
      const board = ready(yield* currentBoard);
      assert.deepEqual(
        board.cards.map((entry) => entry.id),
        ["FF-003"],
      );
      assert.deepEqual(board.unreadable, [
        { fileName: "FF-001.json", reason: "invalid-json" },
        { fileName: "FF-002.json", reason: "invalid-card" },
        { fileName: "FF-004.json", reason: "not-allowed" },
        { fileName: "FF-005.json", reason: "not-allowed" },
        { fileName: "FF-006.json", reason: "invalid-id" },
        { fileName: "a.json", reason: "invalid-id" },
      ]);
    }),
  ),
);

it.effect("leaves the oldest cards out past the file limit", () =>
  withBoard((root) =>
    Effect.gen(function* () {
      yield* writeCards(root, cardFiles([...oneTo(500), 1000]));
      const board = ready(yield* currentBoard);
      assert.equal(board.omitted, 1);
      assert.equal(board.cards.length, 500);
      assert.equal(board.cards[0]?.id, "FF-002");
      assert.equal(board.cards.at(-1)?.id, "FF-1000");
    }),
  ),
);

it.effect("leaves the oldest cards out past the byte limit", () =>
  withBoard((root) =>
    Effect.gen(function* () {
      yield* writeCards(root, cardFiles(oneTo(10), { request: "x".repeat(1_000_000) }));
      const board = ready(yield* currentBoard);
      assert.equal(board.omitted, 2);
      assert.deepEqual(
        board.cards.map((entry) => entry.id),
        oneTo(8).map((n) => `FF-${String(n + 2).padStart(3, "0")}`),
      );
    }),
  ),
);

it.effect("refuses symlinked card files and folders", () =>
  withBoard((root) =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const outside = path.join(root, "outside");
      yield* fs.makeDirectory(outside);
      yield* fs.writeFileString(path.join(outside, "FF-009.json"), card("FF-009"));
      const directory = yield* writeCards(root, {});
      yield* fs.symlink(path.join(outside, "FF-009.json"), path.join(directory, "FF-009.json"));
      assert.deepEqual(yield* currentBoard, {
        state: "ready",
        cards: [],
        unreadable: [{ fileName: "FF-009.json", reason: "not-allowed" }],
        omitted: 0,
      });

      yield* fs.remove(directory, { recursive: true });
      yield* fs.symlink(outside, directory);
      assert.deepEqual(yield* currentBoard, { state: "error", reason: "path-refused" });
    }),
  ),
);

it.effect("does not create a missing folder", () =>
  withBoard((root) =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      assert.deepEqual(yield* currentBoard, { state: "absent" });
      assert.deepEqual(yield* fs.readDirectory(root), []);
    }),
  ),
);

it.effect("marks passes that no longer prove the current code", () =>
  withBoard((root) =>
    Effect.gen(function* () {
      const entry = (check: string, by: string, status = "PASS") => ({ check, by, status });
      yield* writeCards(root, {
        "FF-001.json": card("FF-001", {
          evidence_since: 4,
          qa_since: 7,
          delivery_since: 1,
          evidence: [
            entry("lint", "builder"),
            entry("open-pr", "integrations"),
            entry("Product Tests", "integrations"),
            entry("lint", "builder", "FAIL"),
            entry("review", "qa"),
            entry("build", "builder"),
            entry("product-tests", "chief-of-staff"),
            entry("review", "qa"),
          ],
          delivery: [
            { kind: "pr", url: "https://example.test/1", ts: "t1" },
            { kind: "pr", url: "https://example.test/2", ts: "t2" },
          ],
        }),
      });
      const [only] = ready(yield* currentBoard).cards;
      assert.deepEqual(
        only?.evidence.map((evidence) => evidence.stale),
        [true, false, true, false, true, false, true, false],
      );
      assert.equal(only?.evidence[0]?.status, "PASS");
      assert.deepEqual(
        only?.deliveries.map((delivery) => delivery.current),
        [false, true],
      );
    }),
  ),
);

it.effect("picks the evidence that counts for each check, as factory.py does", () =>
  withBoard((root) =>
    Effect.gen(function* () {
      const entry = (status: string, by: string, column?: string, check = "lint") => ({
        check,
        status,
        by,
        column,
      });
      const fail = entry("FAIL", "qa", "qa");
      const chief = "chief-of-staff";
      // Two spellings are one check only when factory.py's `slug` says so.
      const spelled = (failed: string, passed: string, same: boolean) => ({
        evidence: [entry("FAIL", "qa", "qa", failed), entry("PASS", chief, "qa", passed)],
        current: [!same, true],
      });
      const rows = [
        { evidence: [entry("PASS", "builder"), entry("PASS", "builder")], current: [false, true] },
        { evidence: [fail, entry("PASS", "builder", "qa")], current: [true, false] },
        { evidence: [fail, entry("NOT_RUN", "qa", "qa")], current: [true, false] },
        { evidence: [fail, entry("NOT_RUN", chief, "build")], current: [false, true] },
        { evidence: [fail, entry("PASS", "qa", "build")], current: [true, false] },
        { evidence: [fail, entry("PASS", "qa", "review")], current: [false, true] },
        {
          evidence: [
            entry("FAIL", chief, "qa", "product-tests"),
            entry("PASS", chief, "build", "Product Tests"),
          ],
          current: [true, false],
        },
        // Old records carry no column: they replace a failure only while still valid.
        { evidence: [fail, entry("PASS", "qa")], current: [false, true] },
        { evidence: [fail, entry("PASS", "qa")], qa_since: 2, current: [true, false] },
        spelled("lınt", "lint", false),
        spelled("maẞ", "MASS", true),
        spelled("ΑΣ.Β", "ας-β", true),
        spelled("Ꭰ", "ꭰ", true),
        spelled("e\u0301-\u2163-\u00bd", "É IV 1 2", true),
        spelled("a\u0345b", "aιb", true),
        // A combining mark with no composed letter separates words, as in Python.
        spelled("x\u0300y", "x-y", true),
      ];
      yield* writeCards(
        root,
        Object.fromEntries(
          rows.map(({ current: _, ...extra }, index) => {
            const id = `FF-${String(index + 1).padStart(3, "0")}`;
            return [`${id}.json`, card(id, extra)];
          }),
        ),
      );
      assert.deepEqual(
        ready(yield* currentBoard).cards.map((only) => only.evidence.map((e) => e.current)),
        rows.map((row) => row.current),
      );
    }),
  ),
);

it.effect("fails for an unknown project", () =>
  withBoard(() =>
    Effect.gen(function* () {
      const service = yield* FactoryBoard.FactoryBoard;
      const error = yield* Effect.flip(Stream.runHead(service.stream(ProjectId.make("missing"))));
      assert.equal(error.reason, "project-not-found");
    }),
  ),
);

// No file changes here, so only the retry can bring the board back.
it.effect("retries after a read error that goes away", () => {
  let failing = true;
  return withBoard(
    (root) =>
      Effect.gen(function* () {
        yield* writeCards(root, cardFiles([1]));
        const seen = yield* watchBoard;
        assert.deepEqual(yield* Queue.take(seen), { state: "error", reason: "read-failed" });
        failing = false;
        yield* TestClock.adjust("2 seconds");
        assert.equal(ready(yield* Queue.take(seen)).cards.length, 1);
      }),
    (real) => ({
      ...real,
      readDirectory: (directory, options) =>
        failing
          ? Effect.fail(
              PlatformError.systemError({
                _tag: "PermissionDenied",
                module: "FileSystem",
                method: "readDirectory",
              }),
            )
          : real.readDirectory(directory, options),
    }),
  );
});

// Too few round trips can only let a reread slip by, never fail correct code.
const ROUND_TRIPS = 10;

/** Runs a change and waits until a watcher on `directory` reports `name`. */
const heard = Effect.fn("test.heard")(function* <A, E, R>(
  directory: string,
  name: string,
  change: Effect.Effect<A, E, R>,
) {
  const reported = yield* Deferred.make<void>();
  yield* Effect.acquireRelease(
    Effect.sync(() =>
      NodeFS.watch(directory, (_event, seen) => {
        if (seen === name) Deferred.doneUnsafe(reported, Effect.void);
      }),
    ),
    (watcher) => Effect.sync(() => watcher.close()),
  );
  yield* change;
  yield* Deferred.await(reported);
  // Round trips through the file system let the board act on the same event.
  const fs = yield* FileSystem.FileSystem;
  yield* Effect.replicateEffect(fs.stat(directory), ROUND_TRIPS, { discard: true });
}, Effect.scoped);

// The watchers are real, but the grouping window only closes when the test clock moves.
it.effect("does not reread for changes that cannot touch the cards", () => {
  let reads = 0;
  return withBoard(
    (root) =>
      Effect.gen(function* () {
        const fs = yield* FileSystem.FileSystem;
        const path = yield* Path.Path;
        const directory = yield* writeCards(root, cardFiles([1]));
        const seen = yield* watchBoard;
        assert.equal(ready(yield* Queue.take(seen)).cards[0]?.column, "backlog");

        for (const [folder, name] of [
          [root, "notes.txt"],
          [path.join(root, "factory"), "trail.jsonl"],
        ] as const) {
          yield* heard(folder, name, fs.writeFileString(path.join(folder, name), "x"));
          yield* TestClock.adjust("250 millis");
        }

        // Positive control: a card change is still read.
        yield* heard(
          directory,
          "FF-001.json",
          fs.writeFileString(path.join(directory, "FF-001.json"), card("FF-001", { column: "qa" })),
        );
        yield* TestClock.adjust("250 millis");
        assert.equal(ready(yield* Queue.take(seen)).cards[0]?.column, "qa");
        assert.equal(reads, 2);
      }),
    (real) => ({
      ...real,
      readDirectory: (directory, options) =>
        Effect.suspend(() => {
          reads += 1;
          return real.readDirectory(directory, options);
        }),
    }),
  );
});

// Live: the watcher, its grouping window and the retry run on real time.
it.live("emits again when the folder appears and when a card changes", () =>
  withBoard((root) =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const seen = yield* watchBoard;
      assert.deepEqual(yield* Queue.take(seen), { state: "absent" });

      // Built aside and moved in, so no half-written folder is ever read.
      const staging = path.join(root, "staging");
      yield* writeCards(staging, {});
      yield* fs.rename(path.join(staging, "factory"), path.join(root, "factory"));
      assert.equal(ready(yield* Queue.take(seen)).cards.length, 0);

      const file = path.join(root, "factory", "cards", "FF-001.json");
      yield* fs.writeFileString(`${file}.tmp`, card("FF-001"));
      yield* fs.rename(`${file}.tmp`, file);
      assert.equal(ready(yield* Queue.take(seen)).cards[0]?.column, "backlog");

      yield* fs.writeFileString(`${file}.tmp`, card("FF-001", { column: "build" }));
      yield* fs.rename(`${file}.tmp`, file);
      assert.equal(ready(yield* Queue.take(seen)).cards[0]?.column, "build");
    }),
  ),
);

it.live("keeps watching after factory/ is renamed and recreated", () =>
  withBoard((root) =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      yield* writeCards(root, cardFiles([1]));
      const seen = yield* watchBoard;
      assert.equal(ready(yield* Queue.take(seen)).cards[0]?.id, "FF-001");

      yield* fs.rename(path.join(root, "factory"), path.join(root, "old"));
      assert.deepEqual(yield* Queue.take(seen), { state: "absent" });

      const staging = path.join(root, "staging");
      yield* writeCards(staging, cardFiles([2]));
      yield* fs.rename(path.join(staging, "factory"), path.join(root, "factory"));
      assert.equal(ready(yield* Queue.take(seen)).cards[0]?.id, "FF-002");
    }),
  ),
);

it.live("recovers when the project root reappears", () =>
  withBoard((root) =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const directory = yield* writeCards(root, cardFiles([1]));
      const seen = yield* watchBoard;
      assert.equal(ready(yield* Queue.take(seen)).cards.length, 1);

      yield* fs.rename(root, `${root}.gone`);
      assert.deepEqual(yield* Queue.take(seen), { state: "absent" });
      yield* fs.rename(`${root}.gone`, root);
      assert.equal(ready(yield* Queue.take(seen)).cards[0]?.column, "backlog");

      yield* fs.writeFileString(
        path.join(directory, "FF-001.json.tmp"),
        card("FF-001", { column: "build" }),
      );
      yield* fs.rename(
        path.join(directory, "FF-001.json.tmp"),
        path.join(directory, "FF-001.json"),
      );
      assert.equal(ready(yield* Queue.take(seen)).cards[0]?.column, "build");
    }),
  ),
);

it.live("is not postponed by constant writes", () =>
  withBoard((root) =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const directory = yield* writeCards(root, cardFiles([1]));
      const seen = yield* watchBoard;
      assert.equal(ready(yield* Queue.take(seen)).cards[0]?.column, "backlog");

      const file = path.join(directory, "FF-001.json");
      yield* fs
        .writeFileString(`${file}.tmp`, card("FF-001", { column: "build" }))
        .pipe(Effect.andThen(fs.rename(`${file}.tmp`, file)), Effect.forever, Effect.forkScoped);
      assert.equal(ready(yield* Queue.take(seen)).cards[0]?.column, "build");
    }),
  ),
);
