"""Idempotence, leakage and end-to-end tests."""
import os, shutil, zipfile, duckdb, pytest
from datetime import date
import raw as R, stage as S, checks as C, run as RUN
import synth
from conftest import SNAP, make_built

TABLES = ["stg_complaints_all", "stg_rejects", "stg_complaints", "stg_recalls", "stg_investigations", "core_complaint"]

def fps(con): return {t: S.fingerprint(con, t) for t in TABLES}

def test_rebuild_same_db_and_fresh_db_give_identical_rows(tmp_path):
    con, raw_dir, *_ = make_built(str(tmp_path)); a = fps(con)
    S.build(con, raw_dir); assert fps(con) == a                      # rebuild in place
    con2 = duckdb.connect(); S.build(con2, raw_dir); assert fps(con2) == a   # fresh database
    assert con.execute("select * from core_complaint").fetchall() == con2.execute("select * from core_complaint").fetchall()  # same order too

def test_reingesting_same_files_changes_nothing(tmp_path):
    con, raw_dir, files_dir, *_ = make_built(str(tmp_path)); a = fps(con); m = R.read_manifest(raw_dir)
    R.ingest_dir(raw_dir, files_dir, SNAP); R.ingest_dir(raw_dir, files_dir, date(2024, 7, 9))
    assert R.read_manifest(raw_dir) == m
    S.build(con, raw_dir); assert fps(con) == a

def _truncate(src_dir, dst_dir, cutoff):
    """Copy the complaint zips keeping only rows with LDATE <= cutoff (as the file would have looked on that day)."""
    os.makedirs(dst_dir, exist_ok=True)
    for n in os.listdir(src_dir):
        if n.startswith("COMPLAINTS"):
            with zipfile.ZipFile(os.path.join(src_dir, n)) as z: lines = z.read(z.namelist()[0]).decode().split("\n")
            keep = [l for l in lines if l and (len(l.split("\t")) < 17 or l.split("\t")[16] <= cutoff.strftime("%Y%m%d"))]
            with zipfile.ZipFile(os.path.join(dst_dir, n), "w") as z: z.writestr(n.replace(".zip", ".txt"), "\n".join(keep) + "\n")
        else: shutil.copy(os.path.join(src_dir, n), dst_dir)

def test_leakage_as_of_reproducibility(tmp_path):
    """Core rows known on day T are identical whether built from the full file or from the file as it looked on day T."""
    con, raw_dir, files_dir, *_ = make_built(str(tmp_path / "full"))
    T = date(2021, 6, 30)
    cut = str(tmp_path / "cutfiles"); _truncate(files_dir, cut, T)
    raw2 = str(tmp_path / "raw2"); R.ingest_dir(raw2, cut, SNAP); con2 = duckdb.connect(); S.build(con2, raw2)
    full = con.execute("select * from core_complaint where known_as_of <= date '2021-06-30' order by odino").fetchall()
    asof = con2.execute("select * from core_complaint order by odino").fetchall()
    assert len(full) > 20 and full == asof

def test_leakage_future_rows_do_not_change_earlier_rows(tmp_path):
    con, raw_dir, files_dir, paths, _ = make_built(str(tmp_path))
    before = con.execute("select * exclude (source_snapshot) from core_complaint where known_as_of <= date '2022-12-31' order by odino").fetchall()
    p = paths["COMPLAINTS_RECEIVED_2021-2024.zip"]
    with zipfile.ZipFile(p) as z: txt = z.read(z.namelist()[0]).decode()
    extra = "\n".join(synth.complaint(30_000_000 + i, date(2024, 6, 1), fire="Y") for i in range(50)) + "\n"
    with zipfile.ZipFile(p, "w") as z: z.writestr("x.txt", txt + extra)
    R.ingest_file(raw_dir, p, date(2024, 7, 10)); S.build(con, raw_dir)
    after = con.execute("select * exclude (source_snapshot) from core_complaint where known_as_of <= date '2022-12-31' order by odino").fetchall()
    assert before == after and con.execute("select count(*) from core_complaint where odino >= 30000000").fetchone()[0] == 50

def test_leakage_incident_date_cannot_change_core(tmp_path):
    con, raw_dir, files_dir, paths, _ = make_built(str(tmp_path / "a"))
    other = str(tmp_path / "o"); shutil.copytree(files_dir, other)
    p = os.path.join(other, "COMPLAINTS_RECEIVED_2015-2020.zip")
    with zipfile.ZipFile(p) as z: lines = z.read(z.namelist()[0]).decode().split("\n")
    def bump(l):
        f = l.split("\t")
        if len(f) > 16 and f[7]: f[7] = "20000101"
        return "\t".join(f)
    with zipfile.ZipFile(p, "w") as z: z.writestr("x.txt", "\n".join(bump(l) for l in lines))
    raw2 = str(tmp_path / "raw2"); R.ingest_dir(raw2, other, SNAP); con2 = duckdb.connect(); S.build(con2, raw2)
    assert S.fingerprint(con, "core_complaint") == S.fingerprint(con2, "core_complaint")

def test_known_as_of_is_ldate_not_incident_date(built):
    con = built[0]
    assert con.execute("select count(*) from core_complaint c join stg_complaints s using (odino) where c.known_as_of <> s.datea").fetchone()[0] == 0
    assert con.execute("select count(*) from stg_complaints where incident_date_audit_only is not null and incident_date_audit_only >= known_as_of").fetchone()[0] == 0

def test_cli_end_to_end_and_shrink_guard(tmp_path):
    files = str(tmp_path / "files"); synth.build_files(files); wd = str(tmp_path)
    args = ["--raw-dir", f"{wd}/raw", "--db", f"{wd}/db/n.duckdb", "--min-core-rows", "100"]
    assert RUN.main(["ingest", "--dir", files, "--snapshot-date", "2024-07-01"] + args) == 0
    assert RUN.main(["build"] + args) == 0                                          # second run: same data, passes
    assert RUN.main(["build"] + args[:-1] + ["10000"]) == 1                          # row floor not met -> non-zero exit
    con = duckdb.connect(f"{wd}/db/n.duckdb"); assert con.execute("select count(*) from core_complaint").fetchone()[0] > 150

def test_loader_rejects_wrong_file_kind(tmp_path):
    p = tmp_path / "COMPLAINTS_RECEIVED_BAD.zip"
    with zipfile.ZipFile(p, "w") as z: z.writestr("a.txt", "a\tb\tc\n" * 50)
    raw_dir = str(tmp_path / "raw"); R.ingest_file(raw_dir, str(p), SNAP); con = duckdb.connect(); S.build(con, raw_dir)
    assert con.execute("select count(*) from core_complaint").fetchone()[0] == 0
    assert "layout_short_rows" in C.failed(C.run_checks(con, raw_dir))

def test_fetch_with_fake_network_stores_all_files(tmp_path, monkeypatch):
    import io
    class Resp(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *a): pass
    seen = []
    def opener(req, timeout=0): seen.append(req.full_url); return Resp(b"PK-fake-" + req.full_url.encode())
    out = R.fetch(str(tmp_path / "raw"), date(2024, 7, 1), opener=opener)
    assert len(out) == 5 and set(out.values()) == {"stored"} and all(u.startswith("https://static.nhtsa.gov/odi/ffdd/") for u in seen)
    assert set(R.fetch(str(tmp_path / "raw"), date(2024, 7, 2), opener=opener).values()) == {"unchanged"}
