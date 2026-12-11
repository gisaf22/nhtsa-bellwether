import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pytest, duckdb
import raw as R, stage as S
import synth
from datetime import date

SNAP = date(2024, 7, 1)

def make_built(tmp, files_dir=None, snap=SNAP, **kw):
    files_dir = files_dir or os.path.join(tmp, "files")
    paths, expect = synth.build_files(files_dir, **kw)
    raw_dir = os.path.join(tmp, "raw"); R.ingest_dir(raw_dir, files_dir, snap)
    con = duckdb.connect(); S.build(con, raw_dir)
    return con, raw_dir, files_dir, paths, expect

@pytest.fixture(scope="session")
def built(tmp_path_factory):
    return make_built(str(tmp_path_factory.mktemp("b")))
