# NHTSA data layer (minimal, must-have only)

**Verdict:** raw → staging → core + tests + daily run, built and tested on synthetic NHTSA-shaped files (25 tests pass, 13 s on 1.1M synthetic rows). **Not yet run on real files**: the cloud sandbox gets 403 from nhtsa.gov, so Fred runs one command on the Mac.
Cost: $0, no LLM calls, no cloud spend (GitHub Actions free minutes only).
Out of scope here: weather, sales, embeddings, LLM calls, company scoring, recall prediction.

## Flow
```mermaid
flowchart LR
 D[NHTSA zips]:::done --> R[raw: dated, read-only, hashed]:::done --> S[staging: UTF-8, typed, rejects, dedupe by ODINO]:::done --> C[core_complaint: one clean table]:::done --> T[checks + tests]:::done
 T --> X[RUN ON REAL FILES - we are here]:::now --> N[next slice: features + labels]:::next
 X -. daily cron .-> D
 classDef done fill:#bbf7d0,stroke:#15803d
 classDef now fill:#fde68a,stroke:#b45309
 classDef next fill:#bfdbfe,stroke:#1d4ed8
```
Analogy: **raw** is the sealed receipt box (never edited), **staging** is the accountant sorting receipts (every one is either filed or put in a "rejected" tray with a reason), **core** is the clean ledger.

## One command on the Mac (Fred)
```
python3 -m venv .venv && .venv/bin/pip install duckdb pytest
.venv/bin/python data_layer/run.py ingest --dir ../data_nhtsa --min-core-rows 1000000
```
It copies your already-downloaded zips into `data/raw/<kind>/<today>/`, builds `data/nhtsa.duckdb`, and prints PASS/WARN/FAIL for every check. Paste the output back. Daily after that: `run.py daily` (downloads, builds, checks); exit code 1 if any hard check fails.

## Layers
| Layer | What it holds | Rules |
|---|---|---|
| raw | the 3 complaint zips, recall zip, investigation zip, byte-exact | `raw/<kind>/<YYYY-MM-DD>/<file>`, read-only, sha256 in `manifest.jsonl`; same name + date + different bytes = error; identical to the previous snapshot = not stored again; build refuses if a hash no longer matches |
| staging | `stg_complaints_all` (all rows typed), `stg_rejects` (reason), `stg_complaints` (1 per ODINO), `stg_recalls`, `stg_investigations` | UTF-8 (bad bytes become U+FFFD), rows split on `\n` only, short rows rejected, non-vehicle rejected, bad/future LDATE rejected, model year outside 1950..snapshot year+2 rejected (9999 = unknown), dedupe by ODINO (newest LDATE, then newest snapshot) |
| core | `core_complaint`: odino, **known_as_of**, make, model, model_year, component_l1, component_all, narrative, fire/crash/injury/death flags (+ counts), cmpl_type, source_snapshot | `known_as_of` = LDATE (DATEA equals LDATE in 100% of real rows). **No incident date** (lags median 14 d, 26% > 90 d). No recall/investigation columns. Keep `cmpl_type`: RC/RP complaints come after a recall, so downstream features must exclude them |

## Tests and checks
| Requirement | Where |
|---|---|
| row counts reconcile | test: counts equal generator; check `row_reconciliation`: raw = rejected + valid, valid − dupes = staging = core; floor `--min-core-rows`; no shrink > 1% vs previous run |
| no future dates | test + check: nothing after its snapshot date; LDATE in the future is rejected |
| no duplicates | ODINO unique in core |
| idempotent | rebuild in place, rebuild in a fresh DB, and re-ingest of same files: identical content hashes **and** identical row order |
| leakage | (1) as-of test: core rows known by day T are identical whether built from the full file or from the file truncated at T; (2) adding future complaints never changes earlier rows; (3) changing FAILDATE cannot change core; (4) core columns are exactly the allowed list, none named incident/recall/investigation |
| layout drift | >0.1% short rows fails; DATEA ≠ LDATE share < 99% warns; narrative fill, U+FFFD share, fire-rate sanity warn |
| raw immutability | tamper detection test; re-ingest of changed bytes under the same date refused |

## Scheduled run + CI
| Workflow | Trigger | Does |
|---|---|---|
| `data-layer-ci.yml` | push / PR touching `data_layer/` | pytest on synthetic files, no network |
| `data-layer-daily.yml` | cron 09:17 UTC + manual | pytest → restore raw cache → `run.py daily` → save cache → upload log + manifest |

## Assumed vs verified
| Item | Status |
|---|---|
| Column positions | verified by probe_nhtsa_v2.py against layout files (one investigation field unverifiable; this layer does not use it) |
| Real-data row counts, reject rate, runtime | **not measured**: first real run pending (synthetic: 1.1M rows in 13 s) |
| ODINO is unique per complaint in the real file | assumed (task spec); the `duplicates dropped` count in the first real run will show |
| Scheduled run on GitHub reaches static.nhtsa.gov | assumed; first scheduled run proves it. Scheduled workflows only run from the default branch |
| Raw archive durability | **weak on GitHub**: Actions cache is evicted after 7 days idle. For a durable archive use the Mac (`cron`/`launchd` running `run.py daily`) or add object storage later |
