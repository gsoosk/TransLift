# Commutativity Agents Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A `commute` phase for `/tx-corpus`: a tool lists conflicting operation pairs of an app's reviewed transactions, an analyst agent judges them, a reviewer agent checks and fixes the judgments, and a report tool writes per-app and corpus CSV/JSON.

**Architecture:** Pure functions in `tools/commutelib.py` (candidates, validation, resolution, summary) with three thin CLIs (`commute_pairs.py`, `commute_check.py`, `commute_report.py`), like `reviewlib.py` + `review_batch.py`. Agents write `reviews/<app>/commute/*.json`; tools write `output/<app>/commute/` and `output/_corpus/deliver/commute_*`.

**Tech Stack:** Python 3.11+ standard library only (json, csv, hashlib, argparse, unittest); tests run with `python3 -m unittest discover -s tests -v`.

**Spec:** `plan/2026-12-02-commutativity-agents-design.md`

## Global Constraints

- Agents write only `reviews/<app>/commute/*.json`; tools only `output/`. Never build or run the apps.
- Scope: transactions of the selected kinds (default `explicit`) whose `review.verdict` is `confirmed`, `corrected` or `added`.
- Verdicts: `disjoint-columns`, `commutes`, `conflicts`, `unclear`. Patterns: `disjoint-keys`, `increment`, `conditional-increment`, `same-constant`, `fresh-key-insert`, `other`. Conflict types: `read-write`, `write-write`, `return-value`, `unique-key`, `other`. Confidence: `high`, `medium`, `low`. Review status: `confirmed`, `fixed`.
- Cp = candidate occurrence pairs; Cv = Cp − disjoint-columns; Cc = commutes; rate = Cc/Cv; `unclear` counts as a conflict.
- Exact counts, no sampling; tables may be split into part files.
- Tools run as `python3 tools/<name>.py` with `--help`; no third-party imports (they must run with the system python3).

## Review Focus

1. An app with no `out_reviewed.json`, or no reviewed transaction in scope: tools say so and exit cleanly, the report skips the app.
2. An agent file with invalid JSON or a group in two part files: the check names the file and the group, never crashes.
3. Candidates changed after verdicts were written (new reviews): new occurrences of an existing group are reported as missing from that group; groups that vanished are reported as stale.
4. An operation with no table (unknown table) never forms a pair, and is counted in `ops_without_table`.
5. An override for a `pair_id` that is not in its group is rejected.

---

### Task 1: Candidate pairs (`commutelib.build_candidates`) and `commute_pairs.py`

**Files:**
- Create: `tools/commutelib.py`, `tools/commute_pairs.py`, `tests/test_commute.py`
- Modify: `tools/kitlib.py` (path helpers; fix the comment on `REVIEWS`)

**Interfaces:**
- Produces: `kitlib.commute_out_dir(slug) -> str` (`output/<slug>/commute`), `kitlib.commute_reviews_dir(slug) -> str` (`reviews/<slug>/commute`); `commutelib.build_candidates(app: str, data: dict, kinds: tuple[str, ...] = ('explicit',), blocks: dict[str, str] | None = None) -> dict` returning `{'app', 'kinds', 'coverage': {'in_scope', 'reviewed'}, 'counts': {'ops', 'ops_without_table', 'groups', 'pairs'}, 'transactions': {key: {'id','kind','root','file','line','block'}}, 'tables': {table: [group, ...]}}` where a group is `{'group_id', 'table', 'shared_tables', 'shared_site': bool, 'a': site, 'b': site, 'pairs': [{'pair_id', 'a': {'key','n'}, 'b': {'key','n'}}]}` and a site is `{'op','api','call','at','reads','writes','loop','cond','flags','sql'}` (sql whitespace-collapsed, at most 300 chars).
- Ids: `pair_id` = first 12 hex of sha1 over the JSON of the two sorted tuples `(key, at, call, sorted reads, sorted writes, dup)` (`dup` numbers repeats of the same tuple inside one transaction, normally 0); `group_id` = first 12 hex of sha1 over the two sorted site tuples `(at, call, sorted reads, sorted writes)`. A pair is a candidate when the write set of one meets the read or write set of the other; it is filed under `min(shared tables)`. `shared_site` is true when the group's pairs come from more than one distinct (key a, key b) combination.

- [ ] **Step 1:** Write tests in `tests/test_commute.py` (`unittest`, fixture dict with two transactions T1 {W stock}, T2 {R stock, W orders}, one unreviewed T3, one implicit T4, one op without tables): `test_self_pair_only_for_writes` (T1 op with itself is a candidate; a read-only op paired with itself is not), `test_read_read_not_candidate`, `test_scope_kinds_and_review` (T3 and T4 excluded; coverage in_scope 3 reviewed 2 for explicit), `test_ids_stable` (same input → same ids; different op order → same pair_id), `test_ops_without_table_counted`, `test_filed_under_first_shared_table`.
- [ ] **Step 2:** Run `python3 -m unittest discover -s tests -v`; expect failures (no module).
- [ ] **Step 3:** Implement `build_candidates` and the kitlib helpers; `commute_pairs.py <apps...> [--kinds explicit,implicit,adhoc]` loads `out_reviewed.json` (missing → message, skip), maps keys to `output/<app>/tx-blocks/<kind>/<NNNNN>_*.md` by glob, writes `output/<app>/commute/candidates.json` with `kitlib.jdump`, prints per-table groups/pairs and coverage, and warns when coverage is below 100%.
- [ ] **Step 4:** Tests pass; `python3 tools/commute_pairs.py macrozheng_mall` reports 494 pairs over 32 tables and coverage 35/35.
- [ ] **Step 5:** Commit `feat(tools): list conflicting operation pairs for the commutativity phase`.

### Task 2: Validation and `commute_check.py`

**Files:**
- Modify: `tools/commutelib.py`, `tests/test_commute.py`
- Create: `tools/commute_check.py`

**Interfaces:**
- Consumes: candidates dict from Task 1.
- Produces: `commutelib.validate_judgment(j: dict, where: str) -> list[str]` (one group or override); `commutelib.load_judgments(slug) -> tuple[list[dict], list[str]]` (all groups from `reviews/<slug>/commute/*.json`, each tagged with `_file`; parse errors); `commutelib.check(cands: dict, groups: list[dict], reviewed: bool = False) -> dict` returning `{'ok': bool, 'errors': [str], 'missing': {table: [group_id]}, 'missing_pairs': {group_id: [pair_id]}, 'stale': [str], 'unreviewed': {table: [group_id]}, 'done': int, 'total': int}`.
- Rules: required `group_id`, `pair_ids`, `verdict`, `confidence`, `evidence` (non-empty list, each item contains `<file>:<line>`), `note`; `pattern` iff `commutes`; `conflict_type` iff `conflicts`; `columns` for `disjoint-columns`; `callers` (non-empty) on `shared_site` groups; overrides carry the same fields plus a `pair_id` from the group's `pair_ids`; a group appears once across all files; `pair_ids` must equal the candidate group's ids (missing ones → `missing_pairs`, unknown ones → `stale`); groups not in the candidates → `stale`. With `reviewed`: `review.status` in (`confirmed`, `fixed`), `review.note` a string, `review.orig` an object when `fixed`.

- [ ] **Step 1:** Tests: `test_valid_group_passes`, `test_pattern_required_for_commutes`, `test_evidence_needs_file_line`, `test_shared_site_needs_callers`, `test_override_pair_not_in_group_rejected` (Review Focus 5), `test_group_in_two_files_rejected` (Review Focus 2), `test_new_occurrence_reported_missing` and `test_vanished_group_is_stale` (Review Focus 3), `test_review_required_when_reviewed`.
- [ ] **Step 2:** Run tests; expect failures.
- [ ] **Step 3:** Implement; `commute_check.py <app> [--reviewed]` prints per table done/total, each error, what is left (next table with missing or unreviewed groups) and `PASS`/`FAIL` (exit 0/1); `commute_check.py <app> --show <table>` prints the table's groups compactly (sites, SQL excerpt, occurrences with transaction root and block path, current state); `--files` lists the transaction blocks once. A missing `candidates.json` tells the user to run `commute_pairs.py`.
- [ ] **Step 4:** Tests pass; `python3 tools/commute_check.py macrozheng_mall` prints FAIL with 0/N done and names the first table.
- [ ] **Step 5:** Commit `feat(tools): validate commutativity judgments`.

### Task 3: Resolution, summary and `commute_report.py`

**Files:**
- Modify: `tools/commutelib.py`, `tests/test_commute.py`
- Create: `tools/commute_report.py`

**Interfaces:**
- Consumes: `check`, `load_judgments`, candidates.
- Produces: `commutelib.resolve(cands: dict, groups: list[dict]) -> list[dict]` (one row per candidate pair, fields as `PAIR_FIELDS`); `commutelib.summarize(app: str, cands: dict, rows: list[dict], stage: str) -> dict` (fields as `SUMMARY_FIELDS`).
- `PAIR_FIELDS`: app, table, shared_tables, group_id, pair_id, shared_site, same_tx, tx_a, root_a, kind_a, op_a, at_a, call_a, rw_a, tx_b, root_b, kind_b, op_b, at_b, call_b, rw_b, verdict, pattern, conflict_type, confidence, overridden, review_status, analyst_verdict, note.
- `SUMMARY_FIELDS`: app, name, stage, kinds, txs_in_scope, txs_reviewed, ops, ops_without_table, groups, Cp, disjoint_columns, Cv, Cc, conflicts, unclear, rate_pct, Cc_excl_fresh_key, rate_excl_fresh_key_pct, one `pattern_<p>` per pattern, one `conflict_<t>` per conflict type, groups_reviewed, groups_fixed, fix_rate_pct.
- `analyst_verdict` is the verdict before the reviewer's fix (`review.orig.verdict`, or for an override, the orig override when recorded), else equal to `verdict`.

- [ ] **Step 1:** Tests: `test_override_wins`, `test_counts_cp_cv_cc_rate` (fixture: 4 pairs, 1 disjoint-columns, 2 commutes of which 1 fresh-key-insert, 1 unclear → Cp 4, Cv 3, Cc 2, rate 66.7, rate_excl 33.3, unclear 1), `test_fix_rate`.
- [ ] **Step 2:** Run tests; expect failures.
- [ ] **Step 3:** Implement; `commute_report.py [apps...]` takes every app with `candidates.json` (or the given ones), skips with a message any app whose analyst check fails, writes `output/<app>/commute.json` (`{'app', 'summary', 'pairs'}`), and `output/_corpus/deliver/commute_pairs.csv`, `commute_summary.csv` (apps plus a TOTAL row with recomputed rates) and `commute_stats.json`; prints the summary table.
- [ ] **Step 4:** Tests pass; `python3 tools/commute_report.py` on the current state says mall's analysis is incomplete and writes no rows for it.
- [ ] **Step 5:** Commit `feat(tools): report commutativity per app and for the corpus`.

### Task 4: Rules, agents, guard, settings, skill phase and docs

**Files:**
- Create: `docs/commutativity-rules.md`, `.claude/agents/java-tx-commute-analyst.md`, `.claude/agents/java-tx-commute-reviewer.md`
- Modify: `tools/guard_paths.py` (WRITE_ALLOW, WHERE, BASH_ALLOW for both agents), `.claude/settings.json` (allow the three tools), `.claude/skills/tx-corpus/SKILL.md` (phase `commute`, continuation runs, not part of `all`), `CLAUDE.md`, `README.md`, the design doc (pairs CSV is per occurrence pair)

**Interfaces:**
- Agents: `java-tx-commute-analyst` (prompt "Analyse commutativity for <app>." / "Continue analysing commutativity for <app>."), `java-tx-commute-reviewer` (prompt "Review commutativity for <app>." / "Continue reviewing commutativity for <app>."); both `tools: Read, Grep, Glob, Write, Bash`, `model: sonnet`; Bash allowed: `python3 tools/commute_check.py`, `rg|grep|ls|wc|head|tail|cat|nl`, `cd`, `find` without exec.
- Guard: both may write `reviews/[^/]+/commute/[^/]+\.json` only.

- [ ] **Step 1:** Test `test_guard_allows_commute_files` in `tests/test_commute.py`: run `tools/guard_paths.py` with a JSON stdin for each agent: Write to `reviews/macrozheng_mall/commute/oms_order.json` exits 0; Write to `reviews/macrozheng_mall/tx/x.json` exits 2; Bash `python3 tools/commute_check.py macrozheng_mall` exits 0; Bash `python3 tools/commute_pairs.py macrozheng_mall` exits 2.
- [ ] **Step 2:** Run; expect failures.
- [ ] **Step 3:** Write the rules document (definitions, what may be assumed, loops, generated keys, verdicts, patterns and conflict types with Java/SQL examples, file format, splitting into parts, how the reviewer records fixes), the two agent files, the guard entries, settings, the skill phase and the doc updates.
- [ ] **Step 4:** Tests pass; `python3 -c "import json; json.load(open('.claude/settings.json'))"` passes.
- [ ] **Step 5:** Commit `feat(workflow): add the commutativity analyst and reviewer agents`.

### Task 5: Pilot on mall

- [ ] **Step 1:** `python3 tools/commute_pairs.py macrozheng_mall`; spawn `java-tx-commute-analyst` with "Analyse commutativity for macrozheng_mall." and continue until `python3 tools/commute_check.py macrozheng_mall` passes.
- [ ] **Step 2:** Spawn `java-tx-commute-reviewer`; continue until `python3 tools/commute_check.py macrozheng_mall --reviewed` passes.
- [ ] **Step 3:** `python3 tools/commute_report.py macrozheng_mall`; report Cp/Cv/Cc/rate, patterns and the fix rate to the user. (Runs only after the user confirms the cost.)
