# OpenCode v1 store support — findings and spec

**Status:** both slices implemented 2026-12-06. `src/legacy.py` reads the v1 JSON file store and v1 SQLite stores (standalone or hybrid), `--legacy-store PATH` merges either, and `tests/test_legacy.py` covers both. The real store was opened read-only throughout.

## Bottom line

- **v1 schema: found.** The `opencode2` 2.4.3 binary contains the v1→v2 importer. It defines the old `session` / `message` / `part` tables, the exact column list, and the token/cost conversion.
- **Real v1 data exists here, but not as a SQLite v1 store.** An archived file-based v1 store covers 2026-01-24 → 2026-02-17 (157 sessions, 723.8M tokens). The live DB's v1 SQLite tables are almost entirely duplicated in `session_v2`.
- **Recommendation: (b) a read-only importer that emits a small v2-shaped projected temp DB**, then reuse `stats.build()` unchanged. It is the only option that merges legacy and v2 data into one report.
- **Biggest risk:** the missing period is mostly the *pre-SQLite JSON file store*, not the SQLite v1 schema the error message names. A v1-SQLite adapter would pass tests and recover almost none of the gap.

## 1. “v1/v2” is the store schema, not the app version

`src/stats.py:243-247` raises “this looks like an OpenCode v1 store” when `session_v2` is absent and `session` is present. That is a table-shape test, not a release test. A v2 binary can open and migrate a v1-schema DB; a v1 binary cannot write `session_v2`. The error message conflates the two.

| Era | App evidence | Store | Dates here |
| --- | --- | --- | --- |
| File JSON | v1.1.25–1.1.59 (session JSON `version`) | `storage/{session,message,part}/*.json` | 2026-01-24 → 2026-02-17 |
| SQLite v1 | v1 package frozen at 1.18.33 (`~/src/opencode-flake/pkgs/opencode.nix`) | `session` + `message` + `part` | 2026-04-13 → 2026-08-15 |
| v2 | `opencode2` 2.4.3 | `session_v2` + `session_message` + `session_part` | 2026-04-13 → now |

Date correction: SQLite says the newest store's first session is **2026-04-13 01:10:25Z**, which is **2026-04-12 18:10 PDT**. The commonly quoted “2026-04-12T18:10 UTC” is local time labelled UTC. The report scopes by local time, so the April 12 session is correct.

## 2. Findings

### 2.1 The migration is the schema of record

Path: `/nix/store/vhscfcna5am808gs9fmzvg6nyagfk2nf-opencode2-2.4.3/bin/opencode2` (Bun-compiled ELF). The strings dump used below is reproducible with `strings -n 6 <binary>`; the relevant blocks are at lines ~421400–423200 of that dump.

- Migration `20260804233008_loose_psylocke` performs `ALTER TABLE 'session' RENAME TO 'session_v2';`.
- The v1 importer detects v1 with `SELECT name FROM sqlite_master WHERE type='table' AND name='session'`, then reads:
  - `SELECT id, project_id, workspace_id, directory, path, time_updated, ... FROM session`
  - `SELECT id, session_id, time_created, time_updated, data FROM message`
  - `SELECT id, message_id, session_id, time_created, time_updated, data FROM part`
- It copies the v1 session columns: `id, project_id, workspace_id, parent_id, slug, directory, path, title, version, share_url, summary_additions, summary_deletions, summary_files, summary_diffs, metadata, cost, tokens_input, tokens_output, tokens_reasoning, tokens_cache_read, tokens_cache_write, revert, permission, agent, model, time_created, time_updated, time_compacting, time_archived`.
- It then **recomputes** session totals from assistant messages:
  `cost: Σ assistant.cost`, `tokens_input: Σ assistant.tokens.input`, `tokens_output: …`, `tokens_reasoning: …`, `tokens_cache_read: Σ assistant.tokens.cache.read`, `tokens_cache_write: …`.
- Session model fallback is the last user message's `model.modelID` + `model.providerID` when `session.model` is absent. A companion migration raises “Previous V2 database contains V1-only session history” when a previous v2 DB still has v1 messages.

v1 SQLite schema (base columns from the embedded DDL; the last group was added by v2 pre-release migrations before the import, so a *virgin* v1 store may lack it):

```text
project(id, worktree, vcs, name, icon_url, icon_color, time_created, time_updated,
        time_initialized, sandboxes, ...)
session(id, project_id, parent_id, slug, directory, title, version, share_url,
        summary_additions, summary_deletions, summary_files, summary_diffs, revert,
        permission, time_created, time_updated, time_compacting, time_archived)
        + workspace_id, path, agent, model, cost, tokens_input, tokens_output,
          tokens_reasoning, tokens_cache_read, tokens_cache_write, metadata
message(id, session_id, time_created, time_updated, data)
part(id, message_id, session_id, time_created, time_updated, data)
```

`message.data` (assistant): `role, time.created, time.completed, cost, tokens.{input, output, reasoning, cache.{read, write}}, modelID, providerID, agent, mode, finish`.
`part.data`: `type` in `text, reasoning, tool, step-start, step-finish, patch, compaction, file, subtask, snapshot`, plus `tool`, `callID`, `state`.

The v1 **file store** is the same data without SQLite:

```text
storage/session/<projectID>/<sessionID>.json   # id, slug, version, projectID, directory,
                                               # title, time.created/updated, summary
storage/message/<sessionID>/<messageID>.json   # same shape as message.data
storage/part/<messageID>/<partID>.json         # same shape as part.data
```

File-store sessions carry **no** model, cost, or token fields; those live only in messages.

### 2.2 What still exists here

**Live DB** `~/.local/share/opencode/opencode.db` (read-only):

| Table | Rows | Range (UTC) |
| --- | --- | --- |
| `session_v2` | ~3,537 | 2026-04-13 01:10 → 2026-12-06 00:54 |
| `session` (v1 shape) | 1,358 | 2026-04-13 01:10 → 2026-08-15 01:02 |
| `message` (v1) | 64,548 | 2026-04-13 01:10 → 2026-08-19 17:47 |
| `part` (v1) | 259,143 | 2026-04-13 01:10 → 2026-08-19 17:47 |
| `session_message` (v2) | ~231.6k | 2026-04-13 01:10 → 2026-12-06 |
| `session_part` (v2) | ~29k | 2026-11-28 → 2026-12-06 |

Counts are from a live store and drift by a row or two while reading; the v1 tables are frozen at 2026-08-19.

1,289 of the 1,358 v1 sessions also exist in `session_v2`. On 1,283 of those, cost and all five counters are **exactly equal**. The other 6 are sessions that were **continued in v2 after migration** (e.g. `ses_018530c12ffexizhEsTzA4PYrm`: v1 froze 2026-08-13 at 10.5M input / $1.36; v2 ran to 2026-11-30 at 76.5M / $11.70). This is the oracle: v2 must win duplicate IDs.

69 v1 sessions are **not** in `session_v2` (2026-08-12 → 2026-08-15, 2,802 messages, 249.1M tokens, $3.51). They were either never imported or deleted in v2; indistinguishable from here.

**Archived file store:** `/home/wes/Documents/opencode-archive/storage-legacy-20260824.tar.gz` (109 MB, sha256 `ad7b2968…c48e92`). It contains 157 sessions, 10,688 messages, 45,517 parts: 2026-01-24 01:35 → 2026-02-17 15:36 PST, 23 local active days, 723,790,133 tokens, $1.198 notional. **Zero** of its session IDs appear in the live DB.

**Deleted/absent:** `~/.local/share/opencode/storage/` now holds only 497 `session_diff/` JSON files and a `migration` marker; those are diffs, not history. `snapshot/` (477 MB) is project-file git snapshots, and `compaction/` holds four Dec-2026 JSONL dumps — neither is v1 session history. There is no `opencode-next.db`, no other `opencode.db*` under `/home/wes`, `~/Backups/opencode` is empty, and no external drive is mounted. No virgin v1 SQLite store exists here.

### 2.3 The gap

`session_v2` did not start fresh in April: it imported the SQLite v1 table. Its 2026-04 range is 61 sessions, all at/after April 13. The archive adds January 24 → February 17 only. Still absent: December 2025 → January 23 and February 18 → April 12.

So “read v1 and cover the full year” is **not achievable on this machine**. Recoverable: 25 days of file-store history (Jan 24 → Feb 17), plus 69 ambiguous August SQLite sessions. The rest was deleted or never written here.

## 3. Field mapping

| Report field | v1 SQLite source | v1 file-store source | Status |
| --- | --- | --- | --- |
| session id | `session.id` | session JSON `id` | present |
| directory | `session.directory` | session JSON `directory` | present |
| model id/provider | `session.model` JSON, else assistant `modelID`/`providerID` | assistant `modelID`/`providerID` | renamed / derivable |
| cost | `session.cost`, else Σ assistant `cost` | Σ assistant `cost` | derivable |
| input | `tokens_input`, else Σ assistant `tokens.input` | Σ assistant `tokens.input` | derivable |
| output | same | same | derivable |
| reasoning | same | same | derivable |
| cache read | same, `tokens.cache.read` | same | derivable |
| cache write | same, `tokens.cache.write` | same | derivable |
| `time_created` | `session.time_created` (integer ms) | `time.created` (integer ms) | present |
| tool calls | `part.data.type='tool'`, `.tool` | part JSON `type='tool'`, `tool` | present |
| compactions | `part.data.type='compaction'` | part JSON `type='compaction'` | **renamed** (current SQL uses `message.data.mode`) |

No report field is **absent** from v1. The differences are renamed (model identity, compaction rows) or derivable (cost and the five counters); the optional document keys still follow the contract's omit-never-null rule.

Notes:

- All 9,554 archived assistant messages and all 54,378 live v1 assistant messages carry `cost`, `tokens.{input,output,reasoning,cache.{read,write}}`, `modelID`, `providerID`; none are missing. Missing counters are therefore a foreign-store risk, not an observed one.
- v1 has **per-message** model identity; the report is per-session. 27/157 archived sessions and 142/1,356 live v1 sessions switch models (up to 9). Normalizing to one model per session (v2 semantics) loses some model attribution; exact attribution would need a `session_model` table and an aggregation change.
- v1 compactions are parts, not messages. The live v1 table has 317 compaction parts in 152 sessions but 327 `message.mode='compaction'` rows; the current query (327) is 10 above the v1 part count and cannot see later v2 compactions (`session_message` has 484 compaction rows for the year).
- Unnamespaced v1 model ids (`big-pickle`, `kimi-k2.5-free`) are fine because `providerID` is separate; labels become `opencode/big-pickle`. They can still split from a namespaced v2 spelling of the same model.

## 4. If v1 lacks cache or reasoning counters

Concrete effect on the archive: `cache_read` is 576.7M of 723.8M tokens (79.7%). If an adapter defaulted it to 0:

- `totals.tokens` falls to 147.1M (**-80%**); the HTML lead figure and text “total tokens” are wrong.
- `totals.cache_share` becomes 0.0. The text renderer prints “cache share 0% (0 of 147M)”; the HTML renderer hides the cache block entirely (`if not share: return ""`).
- `top_models` and `top_projects` shares, and `by_source` shares, are recomputed against the wrong denominator.
- `reasoning` is small here (191k, 0.03%) but the same rule applies; `cache_write` is 7.7M (1.1%).
- If `cost` is missing, `notional_cost` becomes $0.00 and `by_source` collapses to free/unknown; an `opencode-go` allowance with cost 0 becomes free, not allowance.
- Source classification keys on provider + cost. If the model/provider is missing but cost is recorded, `_classify_source` cannot recognise `opencode-go` and reports **paid** instead of **allowance**; with both missing it reports **unknown**. For v1 this is avoidable because every assistant message carries `providerID`.

`contract.json` makes all five counters, `tokens`, and `cache_share` required ints/floats, with no “unknown” member. Do **not** emit 0 for unknown. The honest options are: (i) accept v1 only when every assistant message has the five counters (all observed v1 data does), or (ii) make the counters optional in a future contract version. For optional keys that can legitimately be absent: omit `by_source` when cost is unusable, and omit `range`/`busiest_day`/`peak_hour` when no timestamp exists; never null.

## 5. Options

| Option | Shape | Pros | Cons |
| --- | --- | --- | --- |
| (a) read-only v1 adapter | auto-detect `session` without `session_v2`, run v1 queries, feed the same aggregation | no temp files; smallest fix for a v1-only user | cannot merge with a v2 store; does not read the file store; refactors `build()` |
| (b) importer to v2-shaped temp DB | read v1 sources, write projected `session_v2` + `part` + `message` rows, run existing `build()` | one report; contract untouched; merges sources; source stays read-only; testable against 1,283 exact overlaps | temp-DB lifecycle; dedupe policy; second reader for JSON |
| (c) separate v1 text report | a v1-only one-pager | simplest; no contract risk | forks the artifact; no card/HTML; still no full-year view |

**Recommend (b).** `stats.build()` is one SQL aggregation over three tables; making it polymorphic is a refactor of the hot path. A projected temp DB keeps `sessions.sql`, `tools.sql`, `compactions.sql`, and both renderers unchanged. It can also merge the archive and the live v2 store in one artifact, which (a) cannot.

Projection, not copy: write only the columns the report reads — `session_v2(id, directory, model, cost, tokens_*, time_created)`, `part(session_id, data)` with `{"type":"tool","tool":"…"}`, and `message(session_id, data)` with `{"mode":"compaction"}`. No message text or file content, so the temp DB is small and not a second copy of the personal store. Put it under `tempfile.mkdtemp()`, mode 0700, delete after the run.

Merge policy: **v2 wins by session id** (it is the same, often continued, session); import all file-store sessions (zero overlap); include the 69 v1-only SQLite sessions only behind `--include-v1-orphans`, because v2 may have deleted them deliberately.

## 6. Testability

- **Synthetic v1 SQLite fixture** built from the migration column list above: 2–3 sessions, assistant messages with known `cost` and all five counters, one user message, one tool part (`type='tool'`, `tool='bash'`), one compaction part (`type='compaction'`), one session with `session.model` NULL but message `modelID`/`providerID` set. Assert exact `tokens`, `cache_share`, `notional_cost`, `models`, `tool_calls`, `compactions`, `top_projects`, `months`, `peak_hour`.
- **Synthetic file-store fixture**: the same records as `storage/session|message|part` JSON in a temp dir; assert the same document.
- **Real oracle**: import the live v1 table and diff 1,283 overlapping sessions against `session_v2` on cost + five counters (exact). For the 6 continued sessions, assert v2 wins; this catches a merge that prefers stale v1.
- **Seeded defect 1 (cache key):** with `tokens.cache.read = 1000`, change the adapter key to `cache.reads` (or `cache_read`). Expected `cache_read=0`, `cache_share=0`, `tokens` short by 1000. The test must fail on both the total and the share, not merely run.
- **Seeded defect 2 (compaction source):** count `message.data.mode` instead of `part.data.type`. The fixture has one compaction part and no such message, so the count goes 1 → 0 and the test fails.
- **Cannot be validated here:** a virgin v1 SQLite store (the live one was already extended by v2 pre-releases), v1 versions before 1.1.25, Dec 2025 data, providers that omit cache/reasoning/cost, text or seconds timestamps, malformed/partial JSON, Windows paths, and performance on a full file store.

## 7. Risks and unknowns

- **No virgin v1 SQLite store to test.** The live `session` table is a hybrid; an adapter could be wrong for exactly the store the error message describes.
- **The gap is file JSON, not SQLite.** The importer needs a second reader; v1 SQLite support alone recovers ~nothing here.
- **Duplicate/reappearing sessions.** 1,289 overlaps must resolve to v2; 69 orphans are ambiguous. Never merge at message level.
- **Model fidelity.** v1 model IDs may be unnamespaced and can switch mid-session; per-session normalization loses attribution and can split the model count across eras.
- **Time units.** Observed v1 timestamps are integer milliseconds in both the SQLite and JSON stores, but an older/foreign store may use seconds or ISO text. Normalize with an explicit rule (e.g. `< 1e11` = seconds) and test it; no observed data exercises it.
- **Compaction semantics.** v1 uses parts; v2 uses `session_message.type='compaction'`; the current tool reads `message.mode`. Pick one and test the difference.
- **Existing v2 projection gap.** `part`/`message` stop at 2026-08-19; v2's canonical tool/compaction data is in `session_part`/`session_message`. The report already undercounts post-August tools and compactions. The v1 slice should not silently change those numbers; fix that separately.
- **Privacy.** The temp DB must contain projections only, be 0700, and be deleted; a full copy of `message.data` would be a second unredacted store.
- **Performance.** 259k `part` rows and 231k `session_message` rows; aggregate in SQL, never load JSON blobs into Python.

## 8. Go/no-go and the smallest first slice

**Go, but conditional.** The recoverable history is real and the seed corpus is clean (the archive is fully separate from v2). Do not ship “v1 support = full year”: on this machine it adds 25 days, not December–April.

Smallest complete first slice:

1. `--legacy-storage DIR` reader for the v1 **file store** (session/message/part JSON), with the tarball path and sha documented.
2. Normalize to rows: id, directory, `time_created` (ms), model, cost, five counters, tool calls, compactions.
3. Build the projected temp DB; merge v2 rows first, insert legacy rows by session id (v2 wins); fail closed if any required counter is missing.
4. Run existing `build()` and both renderers; no contract change, no writes to the source.
5. Tests: synthetic file fixture, archive totals, and (second slice) the 1,283-session SQLite oracle.

Second slice, only if a virgin v1 SQLite store appears: add the SQLite reader behind the same importer. Do not add a separate code path for it.

## 9. Implementation note (2026-12-06)

The first slice does **not** project a temp database. `stats.build()` appends the legacy
sessions to its row list and merges their pre-aggregated tool and compaction counts by
session id. That is a smaller complete change than copying ~200k rows into a v2-shaped
file, and the contract, SQL and renderers are untouched.

Verified end to end on the archive: 157 sessions, 723.8M tokens, 244 active days, and a
range starting 2026-01-24 instead of 2026-04-13. A session present in both stores keeps
the v2 row; the test seeds a 10M-token duplicate to prove it.

Second slice (2026-12-06): `--legacy-store` also accepts a SQLite database. A hybrid
database is passed as its own path; sessions already in `session_v2` are skipped, and the
v1-only rows are marked `counts_in_source` so their tool and compaction rows are not added
twice (the main queries already see them once the session rows join the scope). Verified on
the live hybrid: +69 sessions, +249M tokens, +2,758 tool calls, +9 compactions.

The flag is repeatable, so the archive and the hybrid database can be merged in one report
(3,764 sessions, 37.53B tokens, 316 days). Legacy ids are deduped across sources; the first
one wins after v2.

Still open: the Dec 2025 to Jan 23 / Feb 18 to Apr 12 history, which is not on this machine.
The archive covers Jan 24 to Feb 17; rsync.net may hold a backup of the rest and has not
been checked.
