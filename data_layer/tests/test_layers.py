import os, stat, pytest, duckdb
import raw as R, stage as S, checks as C
from config import CORE_COLUMNS
from conftest import SNAP, make_built
from datetime import date

# ---------- RAW ----------
def test_raw_snapshot_is_dated_readonly_and_in_manifest(built):
    con, raw_dir, *_ = built
    man = R.read_manifest(raw_dir)
    assert {m["kind"] for m in man} == {"complaints", "recalls", "investigations"} and all(m["snapshot_date"] == "2024-07-01" for m in man)
    for m in man:
        p = R.entry_path(raw_dir, m); assert os.path.exists(p) and not os.stat(p).st_mode & stat.S_IWUSR

def test_raw_same_file_twice_is_noop_and_changed_bytes_same_date_is_refused(tmp_path):
    con, raw_dir, files_dir, paths, _ = make_built(str(tmp_path))
    assert set(R.ingest_dir(raw_dir, files_dir, SNAP).values()) == {"exists"}
    assert len(R.read_manifest(raw_dir)) == 4
    p = paths["FLAT_INV.zip"]; open(p, "ab").write(b"x")
    with pytest.raises(R.RawError, match="never edited"): R.ingest_file(raw_dir, p, SNAP)

def test_raw_unchanged_file_on_later_date_is_not_stored_again(tmp_path):
    con, raw_dir, files_dir, *_ = make_built(str(tmp_path))
    assert set(R.ingest_dir(raw_dir, files_dir, date(2024, 7, 2)).values()) == {"unchanged"}
    assert not os.path.exists(os.path.join(raw_dir, "complaints", "2024-07-02"))

def test_raw_tampering_is_detected_and_blocks_build(tmp_path):
    con, raw_dir, *_ = make_built(str(tmp_path))
    e = R.latest_entries(raw_dir)[0]; p = R.entry_path(raw_dir, e); os.chmod(p, 0o644); open(p, "ab").write(b"tamper")
    assert R.verify_integrity(raw_dir)
    with pytest.raises(R.RawError, match="integrity"): S.build(duckdb.connect(), raw_dir)

def test_new_snapshot_of_changed_file_supersedes_old_one_without_touching_it(tmp_path):
    con, raw_dir, files_dir, paths, _ = make_built(str(tmp_path))
    old = os.path.join(raw_dir, "recalls", "2024-07-01", "FLAT_RCL_POST_2010.zip"); h = R.sha256(old)
    import zipfile; zipfile.ZipFile(paths["FLAT_RCL_POST_2010.zip"], "a").writestr("extra.txt", "x")
    assert R.ingest_file(R.__dict__["os"].path.join(str(tmp_path), "raw"), paths["FLAT_RCL_POST_2010.zip"], date(2024, 7, 5)) == "stored"
    assert R.sha256(old) == h
    assert [e["snapshot_date"] for e in R.latest_entries(raw_dir) if e["kind"] == "recalls"] == ["2024-07-05"]

# ---------- STAGING ----------
def test_row_counts_reconcile_with_generator(built):
    con, _, _, _, ex = built
    n = lambda q: con.execute(q).fetchone()[0]
    rej = dict(con.execute("select reject_reason, count(*) from stg_rejects group by 1").fetchall())
    assert rej == {k: ex[k] for k in ("not_vehicle", "bad_ldate", "future_ldate", "bad_model_year", "short_row")}
    assert n("select count(*) from stg_complaints_all") == ex["valid"] + ex["dup_rows"] + sum(rej.values())
    assert n("select count(*) from stg_complaints") == ex["valid"] + 1          # 2 dup rows collapse to 1 ODINO
    assert n("select count(*) from core_complaint") == n("select count(*) from stg_complaints")

def test_dedupe_by_odino_newest_ldate_wins_and_ties_prefer_later_file(built):
    con = built[0]
    r = con.execute("select known_as_of, component_l1, narrative from core_complaint where odino = 15000000").fetchall()
    assert len(r) == 1 and r[0][1] == "BRAKES" and r[0][2].startswith("Brakes updated")

def test_types_and_cleaning(built):
    con = built[0]
    t = dict(con.execute("describe core_complaint").fetchall()[i][:2] for i in range(len(CORE_COLUMNS)))
    assert t["odino"] == "BIGINT" and t["known_as_of"] == "DATE" and t["model_year"] == "INTEGER" and t["fire_flag"] == "BOOLEAN"
    r = con.execute("select make, model, component_l1, component_all from core_complaint where make = 'MAKE02' limit 1").fetchone()
    assert r[:2] == ("MAKE02", "MODEL02")
    assert con.execute("select count(*) from core_complaint where component_all like '%,%' and component_l1 = 'ELECTRICAL SYSTEM'").fetchone()[0] > 0

def test_utf8_preserved_whitespace_collapsed_blank_is_null(built):
    con = built[0]
    s = con.execute("select narrative from core_complaint where odino = 10000000 + 5").fetchone()[0]
    assert s == "Café smell, “smoke” \U0001F525 from vents and then the dash went dark."   # \r inside text did not split the row
    assert con.execute("select count(*) from core_complaint where narrative = ''").fetchone()[0] == 0
    assert con.execute("select narrative is null from core_complaint where odino = 10000017").fetchone()[0]

def test_flags(built):
    con = built[0]
    r = con.execute("select fire_flag, crash_flag, injury_flag, death_flag from core_complaint where odino = 10000000 + 22").fetchone()
    assert r == (True, True, False, False)
    assert con.execute("select injury_flag, injured from core_complaint where odino = 10000013").fetchone() == (True, 2)
    assert con.execute("select death_flag from core_complaint where odino = 10000029").fetchone()[0]

def test_recalls_and_investigations_staged_deduped(built):
    con = built[0]
    assert con.execute("select count(*), count(distinct campno) from stg_recalls").fetchone() == (5, 5)
    assert con.execute("select count(*) from stg_investigations").fetchone()[0] == 3

# ---------- CORE contract ----------
def test_core_columns_exact_and_no_incident_or_recall_fields(built):
    con = built[0]
    assert [r[0] for r in con.execute("describe core_complaint").fetchall()] == CORE_COLUMNS
    assert not [c for c in CORE_COLUMNS if "incident" in c or "recall" in c or "faildate" in c]

def test_no_future_dates_and_no_duplicates(built):
    con = built[0]
    assert con.execute("select count(*) from core_complaint where known_as_of > date '2024-07-01'").fetchone()[0] == 0
    assert con.execute("select count(*) - count(distinct odino) from core_complaint").fetchone()[0] == 0

# ---------- CHECKS ----------
def test_checks_pass_on_clean_build(built):
    con, raw_dir, *_ = built
    res = C.run_checks(con, raw_dir, min_core_rows=100)
    assert not C.failed(res), C.format_checks(res)

def test_checks_catch_injected_problems(tmp_path):
    con, raw_dir, *_ = make_built(str(tmp_path))
    con.execute("insert into core_complaint select * from core_complaint limit 1")
    assert "no_duplicate_odino" in C.failed(C.run_checks(con, raw_dir))
    con.execute("update core_complaint set known_as_of = date '2030-01-01' where odino = 10000001")
    assert "no_future_dates" in C.failed(C.run_checks(con, raw_dir))
    assert "min_core_rows" in C.failed(C.run_checks(con, raw_dir, min_core_rows=10**7))
    con.execute("alter table core_complaint add column incident_date date")
    f = C.failed(C.run_checks(con, raw_dir)); assert "core_columns_exact" in f and "no_leaky_columns" in f

def test_shrink_check_uses_previous_run(tmp_path):
    con, raw_dir, *_ = make_built(str(tmp_path)); log = str(tmp_path / "log.jsonl")
    assert not C.failed(C.run_checks(con, raw_dir, log_path=log))
    con.execute("delete from core_complaint where odino % 10 = 0")
    assert "no_unexpected_shrink" in C.failed(C.run_checks(con, raw_dir, log_path=log))
