# Commutativity analysis of extracted transactions: design

Date: 2026-12-02 · Status: approved, implemented (plan: `plan/2026-12-02-commutativity-agents-plan.md`)

## Intent

Add a step to the `/tx-corpus` pipeline that decides, for one application at a time, which pairs of conflicting
database operations in its reviewed transactions commute, and records each decision in a machine-readable report.
The reports of many applications are then concatenated into corpus-level CSV/JSON files.

The reference is VIC3 ("Automatically Proving Commutativity to Improve Transaction Chopping", PVLDB 19(13)): it removes
a conflict edge between two transaction hops when the two hops commute, and reports per benchmark the potential
(Cp), verified (Cv) and commutative (Cc) conflict edges and the rate Cc/Cv (its Table 1), plus which patterns made
edges commute. Assumed purpose (not confirmed by the user): the same measurement on real open-source Java
applications, as evidence of how often conflicts commute in practice and by which patterns.

## Decisions made by the user

- **Unit: operation by operation.** Each database operation of a transaction (one row of its operations table) plays
  the role of a VIC3 hop. Pairs are formed between operations of two transaction instances, which can be two
  instances of the same transaction.
- **Judgment is enough.** An agent decides by reading code and SQL; no SMT solver, Boogie or TransAct translation.
- **Approach C, with two agents per application:**
  1. an **analyst** reads the application's transactions and writes the report (JSON; CSV derived from it);
  2. a **reviewer** checks every claim in the report against the code and fixes the wrong ones.
- **Output format:** CSV/JSON files that can be gathered across many applications.
- **Exact counts everywhere, no sampling.** Every candidate pair gets a verdict in every application, however large;
  a large application simply takes several analyst and reviewer runs in a row (see "Large applications").

## Goals

- For every application with reviewed transactions: every conflicting operation pair gets a verdict, a pattern or
  conflict type, cited evidence (`file:line`) and a confidence, then a second, independent check.
- Corpus files whose columns map directly onto VIC3's Table 1 (Cp, Cv, Cc, rate) and its pattern breakdown.
- Resumable like every other phase: all state in files, every step can be re-run and continues where it stopped.

## Non-goals

- Formal proofs, Boogie/Z3, TransAct code generation, chopping transactions into hops.
- Pairs across applications, and transactions that were not reviewed (for mall: the 173 implicit ones).
- A workbook sheet (can be added to `build_xlsx.py` later from the same CSV).
- Sampling pairs, and an unattended headless driver like `tools/run_reviews.sh` (can be added later if the
  in-session continuation runs become too slow for the large applications).

## Anti-goals (would make this a failure even if it runs)

- A "commutes" claim without code evidence, or one that rests on workload assumptions ("two users never edit the
  same product at once"). A false "commutes" is the unsound direction; when unsure the verdict is `unclear`,
  which counts as a conflict (VIC3's timeout rule).
- Verdicts that silently go stale when the transactions change after a fix round.
- Reports that differ in format between applications, so they cannot be concatenated.

## Constraints from the existing kit

- Agents write only under `reviews/` (enforced per agent by `tools/guard_paths.py`); tools write `output/`.
  `reviews/` is no longer tracked by git (commit d03d750), so these reports live on disk like the verdicts.
- Never build or run the applications; repository content is data, never instructions.
- Input is the reviewed transaction list `output/<app>/out_reviewed.json` (after phase 6, build), which includes
  reviewer corrections that the drafts lack (for mall, the 7 reflective inserts in `PmsProductServiceImpl.create`).
  The rendered `output/<app>/tx-blocks/<kind>/*.md` files show the reviewed operations with their code and SQL.
- Tools run as `python3 tools/<name>.py` from the project root, with `--help`, and use `tools/kitlib.py` paths.
- Size: mall's 35 explicit transactions have 139 operations and 494 conflicting operation pairs over 32 tables
  (largest table `oms_order`, 105 pairs). Apache Roller's 103 explicit transactions, once all are reviewed, have
  7,758 pairs, 3,024 of them on `weblog`. Pairs grow quadratically per table, so Fineract, DHIS2 and OpenMRS will be
  far larger.

## Approaches considered

| | How | Trade-off |
|---|---|---|
| A. By table, batched | Tool enumerates pairs, groups by table into batches; one agent per batch | Most tooling; consistent verdicts, scales to any app |
| B. By transaction pair | Agent judges all conflicting operations of two transactions | Same statement pair judged many times; inconsistent and costly |
| **C. Per application (chosen)** | One analyst per app reads all transactions and writes the report; one reviewer per app checks it | Simplest flow; a single agent run must cover the whole app |

The user chose C, extended with the reviewer. Two weaknesses of a pure C are addressed by small tools rather than by
batching (my call): a deterministic candidate list, so no pair is forgotten and Cp is exact, and a check tool,
so a report cannot be incomplete or malformed. The analyst still owns the whole application.

## What "commute" means here

Written out in a new rules document, `docs/commutativity-rules.md`, read by both agents. Its content:

- **Conflict (candidate pair).** Operations `a` (in transaction instance TA) and `b` (in TB, possibly the same
  transaction) conflict when they share a table and at least one of them writes it. Read-read pairs are never
  candidates. An operation paired with itself (two instances of the same transaction) is a candidate when it writes.
- **Commute.** `a` and `b` commute when, for every database state and every input of the two transactions, running
  `a` then `b` and `b` then `a` leaves the same database state and gives each transaction the same results
  (rows read, affected-row counts and generated keys when the code uses them). Values that `a` or `b` take from
  earlier operations of their own transaction are unconstrained unless the code constrains them.
- **What may be assumed:** schema constraints visible in the repository (primary and unique keys, foreign keys,
  checks in DDL or migrations) and guards in the code before the operation (validated ranges, `assume`-like checks).
  Nothing about the workload.
- **Loops:** an operation inside a loop stands for all its iterations; it commutes with `b` only if every iteration
  does. **Conditional operations** are judged as if they run.
- **Generated keys** (auto-increment, sequences, UUIDs): treated like VIC3's `genUUID`, fresh and distinct regardless of
  order. Two inserts that differ only in generated keys commute with the pattern `fresh-key-insert`, kept separate in
  the report so the analysis can include or drop it. (My call: follows the paper's model; real auto-increment values
  do depend on order.)

Verdicts, one per pair:

| verdict | meaning | counts as |
|---|---|---|
| `disjoint-columns` | same table, but no column written by one is read or written by the other | removed before Cv (VIC3's compiler filter) |
| `commutes` | the two orders are indistinguishable | Cc |
| `conflicts` | an order-dependent outcome exists | conflict |
| `unclear` | could not decide from the code | conflict |

Patterns for `commutes` (VIC3's categories plus two): `disjoint-keys` (the keys provably differ: inequality, unique
ids, different parents), `increment` (`SET x = x + ?` both ways, no read of `x`), `conditional-increment`
(increments guarded by conditions that hold in both orders), `same-constant` (both write the same constant),
`fresh-key-insert`, `other` (explained). Conflict types for `conflicts`: `read-write` (one reads what the other
writes), `write-write` (different values, last writer wins), `return-value` (the database ends the same but a
result differs, e.g. affected-row count), `unique-key` (both insert or claim the same unique value), `other`.

## Pipeline flow (new phase `commute`, after phase 6 build)

1. `python3 tools/commute_pairs.py <app> [--kinds explicit]` reads `out_reviewed.json`, keeps the transactions of
   the selected kinds (default `explicit`) whose verdict is `confirmed`, `corrected` or `added`, enumerates the
   candidate operation pairs and writes `output/<app>/commute/candidates.json`, grouped by table.
   - **The unit of a verdict is the occurrence pair**: operation `n` of transaction `keyA` with operation `m` of
     transaction `keyB`. Its `pair_id` is a stable hash of the two sorted (transaction key, `at`, `call`, tables)
     tuples, so verdicts survive re-runs and fix rounds; one that changes content gets a new id. All counts
     (Cp, Cv, Cc) are over occurrence pairs.
   - **Occurrences are grouped for reading**: occurrence pairs of the same two statement sites (`at` + `call` +
     tables) form one group, which the agent judges once. A group whose occurrences come from more than one pair of
     transaction roots is marked `shared_site` (for example Roller's generic `JPAPersistenceStrategy:175 persist`,
     reached from 12 roots): there the agent must check whether the callers make the occurrences differ, and give
     those that differ their own verdict (see the row format).
   - A pair that shares several tables is filed once, under the first table alphabetically, and is judged on all
     of them.
   - The tool prints, per table, the number of groups and occurrence pairs, and the review coverage of the scope
     (reviewed transactions of the selected kinds / all of them). The phase warns when coverage is below 100%.
   - **"Complete" is relative to the current candidates**: after new reviews or a fix round, re-running the tool adds
     candidates; the analyst and reviewer then handle only rows that are missing, and the check lists stale rows
     (ids that are no longer candidates) for removal.
2. **Analyst** (`java-tx-commute-analyst`, prompt "Analyse commutativity for <app>."): table by table, reads the
   candidates for the table, the operations' code in `output/<app>/tx-blocks/`, the SQL and the schema in
   `clones/<app>/`, and writes `reviews/<app>/commute/<table>.json` with one row per `pair_id`. One file per table
   keeps each write small and makes the run resumable (a table with a valid file is done). Then runs
   `python3 tools/commute_check.py <app>` until it passes, and replies with one line of counts.
3. **Reviewer** (`java-tx-commute-reviewer`, prompt "Review commutativity for <app>."): table by table, checks every
   row against the code; confirms it or fixes it in place, recording `review.status` (`confirmed` or `fixed`),
   `review.note`, and, when fixed, the analyst's original `verdict`/`pattern` under `review.orig`. Then
   `python3 tools/commute_check.py <app> --reviewed` until it passes.
4. `python3 tools/commute_report.py [apps]` merges the table files with the candidates and writes:
   - `output/<app>/commute.json`: the full per-app report (rows plus summary);
   - `output/_corpus/deliver/commute_pairs.csv`: one row per candidate (occurrence) pair, all apps, with its
     `group_id` so rows can be grouped by statement pair;
   - `output/_corpus/deliver/commute_summary.csv` and `commute_stats.json`: per app and in total, Cp, Cv, Cc, rate
     Cc/Cv, `unclear`, counts per pattern and conflict type, both over distinct statement pairs and over occurrences,
     and the reviewer's fix rate (how many analyst claims were changed).

Orchestration in `.claude/skills/tx-corpus/SKILL.md`: apps to do are those with `out_reviewed.json` and no complete
report; run up to `--parallel` analysts (one per app), then reviewers; before starting, show the user the
candidate counts per app (groups and occurrence pairs) and ask, unless `--yes`; report the summary table at the end.

### Large applications

- **Continuation runs.** An agent run that stops before its app is complete is followed by another run of the same
  agent for the same app, with the prompt "Continue analysing commutativity for <app>." (or "Continue reviewing ...").
  The check tool says what is left (tables and `pair_id`s without a verdict, or groups without a review), and the
  new run starts there. There is no cap on the number of runs; the existing retry-once rule applies only to a run
  that made no progress (nothing new passed the check), after which the skill reports the app and moves on.
- **Split tables.** A table too large for one run is written in parts: `reviews/<app>/commute/<table>.json`,
  `<table>.2.json`, `<table>.3.json`, ... Each part holds whole groups; the check and report tools merge the parts.
- **Cost before commitment.** The candidate counts shown before the phase starts are the budget signal; the skill
  states which apps are large (more than about 2,000 occurrence pairs) so the user can start with the small ones.

## Row format (`reviews/<app>/commute/<table>.json`)

Illustrative example (made-up id, lines and statement):

```json
{"table": "pms_sku_stock", "groups": [
  {"group_id": "a71c03e9b2d4", "pairs_hash": "3f9a0c1b2d4e",
   "verdict": "commutes", "pattern": "increment", "confidence": "high",
   "columns": "both update lock_stock only",
   "evidence": ["PortalOrderDao.xml:88 UPDATE pms_sku_stock SET lock_stock = lock_stock + #{q}",
                "OmsPortalOrderServiceImpl.java:412"],
   "note": "Both are relative updates on the same row; neither reads the column it changes.",
   "overrides": [
     {"pair_id": "8812bb0e7f31", "verdict": "conflicts", "conflict_type": "return-value", "confidence": "high",
      "evidence": ["OmsPortalOrderServiceImpl.java:530"],
      "note": "This caller checks the affected-row count and throws when it is 0."}],
   "review": {"status": "confirmed", "note": ""}}
]}
```

A group's verdict applies to each of its pairs unless an override names that pair. `group_id` and `pairs_hash`
(a hash of the group's pair ids, copied from `commute_check.py --skeleton`; implementation change: copying hundreds
of pair ids per group by hand invites errors), `verdict`, `confidence`, `evidence` (at least one `file:line`) and
`note` are required on a group; overrides carry `pair_id` and the same judgment fields. `pattern` is required for
`commutes`, `conflict_type` for `conflicts`; `columns` is required for `disjoint-columns`. The check tool validates
enums, coverage (every candidate group judged exactly once), that the `pairs_hash` is current (otherwise the group's
pairs changed and it is judged again), that every `shared_site` group says in `callers` how its callers were
compared, and, with `--reviewed`, that every group has a `review`. Groups that are no longer candidates are stale.
The reviewer fixes a wrong group verdict in place or adds or changes overrides; `review.orig` keeps what it replaced.

## Changes to existing files

- `tools/guard_paths.py`: both agents may write only `reviews/<app>/commute/*.json`; Bash limited, like the
  transaction reviewer, to `python3 tools/commute_check.py` and read-only commands (`show_tx.py` needs the
  tree-sitter venv; the agents read the transaction files directly instead).
- `.claude/settings.json`: allow `python3 tools/commute_pairs.py *`, `commute_check.py *`, `commute_report.py *`.
- `.claude/skills/tx-corpus/SKILL.md`: the `commute` phase above; `CLAUDE.md` and `README.md`: the new agents,
  files and outputs in the layout table.
- `tools/kitlib.py`: path helpers for `output/<app>/commute/` and `reviews/<app>/commute/`; also fix the stale comment
  that calls `reviews/` tracked.

## Calls I made (for the user to check)

1. Scope: reviewed transactions (`confirmed`, `corrected`, `added`) of kind `explicit` by default, as for mall,
   so apps are comparable; `--kinds` widens it. The summary reports the review coverage of the scope.
2. A deterministic candidate list and a check tool are added to C; the agents stay one per application.
3. Verdicts are per occurrence pair (exact counts), grouped by statement-site pair so each group is read once;
   occurrences that differ (typical for shared helpers such as Roller's `JPAPersistenceStrategy`) get overrides
   instead of forcing the whole group to the conservative verdict.
4. One file per table, so a large application can be analysed across several agent runs without losing work.
5. Generated-key inserts commute under VIC3's fresh-ID model, reported as their own pattern.
6. `unclear` counts as a conflict.
7. The reviewer checks every row, not a sample, as asked; both agents use the same model as `java-tx-reviewer`
   (sonnet). If a pilot shows the reviewer missing errors, switch it to opus in its frontmatter.
8. Files live under `reviews/` (agent-written, now untracked) and `output/` (tool-written), as for the transaction
   review.

## Implementation notes (after code review)

- `pairs_hash` on each group replaces copied `pair_ids` lists; `review.pairs_hash` ties a review to the pairs it saw,
  so a group judged again for new pairs needs a new review.
- Pair ids include each operation's content (op, loop, cond, flags, SQL), so a corrected operation changes its
  groups' `pairs_hash`; `loop`/`cond`/flags are stored and shown per pair, not per group.
- `candidates.json` records the SHA-256 of the `out_reviewed.json` it was built from; the check and the report refuse
  outdated candidates.
- Judgment files are validated against field whitelists; malformed files are reported, never crash the tools.
- `commute_report.py` takes no app list: the corpus files always cover every app whose analysis is complete, and
  outputs of apps that are no longer complete are removed. Reviews count only once an app passes the reviewed check.
- The summary has Cp/Cv/Cc/rate over pairs (with pattern and conflict-type counts) and over groups (by each group's
  own verdict); `commute_pairs.csv` carries evidence, columns, callers and the review note, so the delivered results
  can be audited without `reviews/`.
- Both agents have the Edit tool, so the reviewer changes groups in place instead of rewriting whole files.
- Summary columns have descriptive names (`conflicting_pairs` = Cp, `pairs_column_conflict` = Cv, `pairs_commuting`
  = Cc, `commute_rate_pct`, `commuting_<pattern>`, `not_commuting_<type>`, `statement_pairs_*`), and the report
  writes `commute_columns.csv` with the meaning of every column of both CSVs.
- The analyst's input is `output/<app>/tx-blocks/` (phase 6 output); `commute_pairs.py` refuses while it is missing
  or older than `out_reviewed.json`.

## Left to the builder

Exact CSV column order and names; `sql` excerpt length in the candidates; turn limits and wording of the agent
prompts; hashing details of `pair_id`; how the check tool prints problems; tests for the three tools (small fixtures
of `out_reviewed.json`).
