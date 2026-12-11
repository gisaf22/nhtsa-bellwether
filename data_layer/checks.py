"""Data checks on a built database. Each returns (name, level, ok, detail). level 'fail' stops the run; 'warn' is reported."""
import json, os, time
import raw as R
from config import CORE_COLUMNS, FORBIDDEN_CORE_SUBSTRINGS, SHRINK_TOLERANCE


def _one(con, sql): return con.execute(sql).fetchone()[0]


def run_checks(con, raw_dir, min_core_rows=1, log_path=None):
    out = []
    def add(name, ok, detail="", level="fail"): out.append((name, level, bool(ok), detail))
    raw_n = _one(con, "select count(*) from stg_complaints_all"); rej = _one(con, "select count(*) from stg_rejects")
    stg = _one(con, "select count(*) from stg_complaints"); core = _one(con, "select count(*) from core_complaint")
    valid = raw_n - rej
    add("raw_integrity", not R.verify_integrity(raw_dir), "raw files match manifest hashes")
    add("row_reconciliation", raw_n > 0 and valid >= stg and stg == core,
        f"raw rows {raw_n:,} = rejected {rej:,} + valid {valid:,}; valid {valid:,} -> dedup by ODINO -> {stg:,} -> core {core:,} (duplicates dropped {valid - stg:,})")
    short = _one(con, "select count(*) from stg_complaints_all where short_row")
    add("layout_short_rows", short <= 0.001 * max(raw_n, 1), f"{short:,} complaint rows with too few fields (> 0.1% means the layout changed or the wrong file was loaded)")
    add("min_core_rows", core >= min_core_rows, f"core rows {core:,} >= floor {min_core_rows:,}")
    add("no_duplicate_odino", _one(con, "select count(*) - count(distinct odino) from core_complaint") == 0, "ODINO unique in core")
    cols = [r[0] for r in con.execute("describe core_complaint").fetchall()]
    add("core_columns_exact", cols == CORE_COLUMNS, "core has exactly the allowed columns")
    add("no_leaky_columns", not [c for c in cols if any(s in c.lower() for s in FORBIDDEN_CORE_SUBSTRINGS)], "no incident/recall/investigation columns in core")
    add("no_nulls_in_keys", _one(con, "select count(*) from core_complaint where odino is null or known_as_of is null or make is null or model is null or model_year is null") == 0, "keys not null")
    add("no_future_dates", _one(con, "select count(*) from core_complaint where known_as_of > source_snapshot") == 0
        and _one(con, "select count(*) from stg_recalls where event_date > snapshot_date") == 0
        and _one(con, "select count(*) from stg_investigations where event_date > snapshot_date") == 0, "no date after its snapshot date")
    add("dates_plausible", _one(con, "select count(*) from core_complaint where known_as_of < date '1990-01-01'") == 0, "known_as_of >= 1990")
    if core:
        eq = _one(con, "select avg((datea = known_as_of)::int) from stg_complaints")
        add("datea_equals_ldate", eq >= 0.99, f"DATEA == LDATE in {eq:.2%} of rows (was 100%; if this drops, a separate arrival date exists and known_as_of must be revisited)", "warn")
        add("narrative_fill", _one(con, "select avg((length(narrative) >= 20)::int) from core_complaint") >= 0.90, "narrative >= 20 chars in >= 90% of rows", "warn")
        add("bad_utf8", _one(con, "select avg((narrative like '%�%')::int) from core_complaint") <= 0.001, "U+FFFD in <= 0.1% of narratives", "warn")
        add("flag_rates_sane", 0 <= _one(con, "select avg(fire_flag::int) from core_complaint") <= 0.2, "fire share within 0-20%", "warn")
        add("reject_rate", rej / max(raw_n, 1) <= 0.35, f"rejected {rej / max(raw_n, 1):.1%} of raw rows (most are non-vehicle: tires, equipment, child seats)", "warn")
    prev = None
    if log_path and os.path.exists(log_path):
        with open(log_path) as f: lines = [json.loads(l) for l in f if l.strip()]
        prev = lines[-1]["core_rows"] if lines else None
    add("no_unexpected_shrink", prev is None or core >= prev * (1 - SHRINK_TOLERANCE), f"core {core:,} vs previous run {prev}")
    if log_path and all(ok for _, lvl, ok, _ in out if lvl == "fail"):
        with open(log_path, "a") as f: f.write(json.dumps(dict(ts=time.time(), core_rows=core, rejected=rej, raw_rows=raw_n)) + "\n")
    return out


def format_checks(res):
    return "\n".join(f"[{'PASS' if ok else ('FAIL' if lvl == 'fail' else 'WARN')}] {n}: {d}" for n, lvl, ok, d in res)


def failed(res): return [n for n, lvl, ok, _ in res if lvl == "fail" and not ok]
