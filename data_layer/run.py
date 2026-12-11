"""CLI.  python run.py ingest|fetch|build|daily ...   (stdlib + duckdb only, $0, no LLM calls)"""
import argparse, os, sys
from datetime import date, datetime, timezone
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import duckdb
import raw as R, stage as S, checks as C


def _today(): return datetime.now(timezone.utc).date()


def do_build(a):
    con = duckdb.connect(a.db); S.build(con, a.raw_dir)
    res = C.run_checks(con, a.raw_dir, a.min_core_rows, os.path.join(a.raw_dir, "run_log.jsonl"))
    print(C.format_checks(res))
    for t in ("core_complaint", "stg_complaints", "stg_rejects", "stg_recalls", "stg_investigations"):
        print(f"{t:22s}{con.execute(f'select count(*) from {t}').fetchone()[0]:>12,}")
    con.close()
    bad = C.failed(res)
    if bad: print("FAILED:", ", ".join(bad)); return 1
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(); sub = ap.add_subparsers(dest="cmd", required=True)
    def common(p):
        p.add_argument("--raw-dir", default="data/raw"); p.add_argument("--db", default="data/nhtsa.duckdb")
        p.add_argument("--min-core-rows", type=int, default=1, help="floor for core rows; real data: 1000000")
    p = sub.add_parser("ingest", help="store local NHTSA files as a dated raw snapshot, then build + check"); common(p)
    p.add_argument("--dir", required=True, help="folder with the downloaded zips (e.g. data_nhtsa)")
    p.add_argument("--snapshot-date", type=date.fromisoformat, default=None, help="YYYY-MM-DD, default today UTC")
    p.add_argument("--no-build", action="store_true")
    p = sub.add_parser("fetch", help="download from static.nhtsa.gov as today's snapshot (needs network)"); common(p)
    p = sub.add_parser("build", help="rebuild staging + core from raw and run checks"); common(p)
    p = sub.add_parser("daily", help="fetch + build + checks (the scheduled job)"); common(p)
    a = ap.parse_args(argv)
    os.makedirs(os.path.dirname(os.path.abspath(a.db)), exist_ok=True); os.makedirs(a.raw_dir, exist_ok=True)
    if a.cmd == "ingest":
        for n, s in R.ingest_dir(a.raw_dir, a.dir, a.snapshot_date or _today()).items(): print(f"{s:10s} {n}")
        return 0 if a.no_build else do_build(a)
    if a.cmd in ("fetch", "daily"):
        for n, s in R.fetch(a.raw_dir).items(): print(f"{s:10s} {n}")
        if a.cmd == "fetch": return 0
    return do_build(a)


if __name__ == "__main__":
    sys.exit(main())
