"""STAGING + CORE: raw files -> typed, deduped tables -> one clean complaint table. Full refresh, deterministic.

Tables
  stg_complaints_all   every raw complaint row, typed (strings stripped, dates parsed, nothing dropped)
  stg_rejects          rows that fail a rule, with reason
  stg_complaints       valid rows, ONE per ODINO (newest known_as_of, then newest snapshot wins)
  stg_recalls / stg_investigations   typed + deduped, staging only (not used by core)
  core_complaint       the one clean table (columns fixed in config.CORE_COLUMNS)
known_as_of = LDATE. DATEA equals LDATE in 100% of real rows, so there is no separate arrival date.
Incident date (FAILDATE) is parsed into staging for audit only and is NOT in core (median lag 14 d, 26% > 90 d).
"""
import csv, io, os, tempfile, zipfile
import duckdb
import raw as R
from config import LAYOUTS, MIN_FIELDS, COMPLAINT_MIN_FIELDS, MIN_MODEL_YEAR, MAX_MODEL_YEAR_AHEAD


def iter_rows(path):
    """UTF-8 (BOM stripped, bad bytes -> U+FFFD). Rows split on \\n only, so a stray \\r inside text does not split a row."""
    if path.lower().endswith(".zip"):
        with zipfile.ZipFile(path) as z, z.open(z.namelist()[0]) as f:
            for l in io.TextIOWrapper(f, encoding="utf-8-sig", errors="replace", newline="\n"): yield l.rstrip("\r\n").split("\t")
    else:
        with open(path, encoding="utf-8-sig", errors="replace", newline="\n") as f:
            for l in f: yield l.rstrip("\r\n").split("\t")


def _load_kind(con, kind, entries, raw_dir):
    cols = LAYOUTS[kind]; names = list(cols); idx = list(cols.values())
    need = COMPLAINT_MIN_FIELDS if kind == "complaints" else MIN_FIELDS[kind]
    con.execute(f"create or replace table raw_{kind}_rows (snapshot_date varchar, src_file varchar, line_no bigint, short_row boolean, "
                + ", ".join(f"{n} varchar" for n in names) + ")")
    for e in (x for x in entries if x["kind"] == kind):
        hdr = ["snapshot_date", "src_file", "line_no", "short_row"] + names
        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8", newline="") as t:
            w = csv.writer(t, lineterminator="\n"); w.writerow(hdr)
            for n, r in enumerate(iter_rows(R.entry_path(raw_dir, e)), 1):
                vals = [(r[i] if i < len(r) else "").replace("\x00", "") for i in idx]
                w.writerow([e["snapshot_date"], e["filename"], n, "1" if len(r) < need else "0"] + vals)
        try:
            con.execute(f"insert into raw_{kind}_rows select snapshot_date, src_file, line_no, short_row = '1', " + ", ".join(names)
                        + f" from read_csv('{t.name}', header=true, all_varchar=true, nullstr='__NULL__', "
                        + "columns={" + ", ".join(f"'{c}': 'VARCHAR'" for c in hdr) + "})")
        finally:
            os.remove(t.name)


STG_SQL = """
create or replace table stg_complaints_all as
select snapshot_date::date as snapshot_date, src_file, line_no::bigint as line_no, short_row,
  try_cast(trim(odino) as bigint) as odino,
  upper(trim(maketxt)) as make, upper(trim(modeltxt)) as model, try_cast(trim(yeartxt) as integer) as model_year,
  trim(compdesc) as component_all,
  upper(trim(split_part(split_part(compdesc, ',', 1), ':', 1))) as component_l1,
  try_strptime(trim(ldate), '%Y%m%d')::date as known_as_of,
  try_strptime(trim(datea), '%Y%m%d')::date as datea,
  try_strptime(trim(faildate), '%Y%m%d')::date as incident_date_audit_only,
  upper(trim(crash)) = 'Y' as crash_flag, upper(trim(fire)) = 'Y' as fire_flag,
  coalesce(try_cast(trim(injured) as integer), 0) as injured, coalesce(try_cast(trim(deaths) as integer), 0) as deaths,
  nullif(trim(regexp_replace(cdescr, '\\s+', ' ', 'g')), '') as narrative,
  upper(trim(cmpl_type)) as cmpl_type, upper(trim(prod_type)) as prod_type
from raw_complaints_rows;

create or replace table stg_rejects as
select *, case
  when short_row then 'short_row'
  when prod_type <> 'V' then 'not_vehicle'
  when odino is null then 'bad_odino'
  when known_as_of is null then 'bad_ldate'
  when known_as_of > snapshot_date then 'future_ldate'
  when model_year is null or model_year < {MIN_YEAR} or model_year > year(snapshot_date) + {AHEAD} then 'bad_model_year'
  when make = '' or model = '' then 'missing_make_model'
end as reject_reason
from stg_complaints_all
where short_row or prod_type <> 'V' or odino is null or known_as_of is null or known_as_of > snapshot_date
   or model_year is null or model_year < {MIN_YEAR} or model_year > year(snapshot_date) + {AHEAD} or make = '' or model = '';

create or replace table stg_complaints as
select * exclude (rn) from (
  select a.*, row_number() over (partition by odino order by known_as_of desc, snapshot_date desc, src_file desc, line_no desc) as rn
  from stg_complaints_all a
  where not short_row and prod_type = 'V' and odino is not null and known_as_of is not null and known_as_of <= snapshot_date
    and model_year >= {MIN_YEAR} and model_year <= year(snapshot_date) + {AHEAD} and make <> '' and model <> ''
) where rn = 1;

create or replace table stg_recalls as
select * exclude (rn) from (
  select campno, upper(trim(maketxt)) as make, upper(trim(modeltxt)) as model, try_cast(trim(yeartxt) as integer) as model_year,
    upper(trim(split_part(compname, ':', 1))) as component_l1, upper(trim(rcltypecd)) as rcl_type,
    coalesce(try_strptime(trim(odate), '%Y%m%d'), try_strptime(trim(rcdate), '%Y%m%d'))::date as event_date,
    snapshot_date::date as snapshot_date,
    row_number() over (partition by campno, upper(trim(maketxt)), upper(trim(modeltxt)), trim(yeartxt), upper(trim(split_part(compname, ':', 1)))
                       order by snapshot_date desc, line_no desc) as rn
  from raw_recalls_rows where not short_row
) where rn = 1 and event_date is not null and event_date <= snapshot_date;

create or replace table stg_investigations as
select * exclude (rn) from (
  select actno, campno, upper(trim(maketxt)) as make, upper(trim(modeltxt)) as model, try_cast(trim(yeartxt) as integer) as model_year,
    upper(trim(split_part(compname, ':', 1))) as component_l1,
    try_strptime(trim(odate), '%Y%m%d')::date as event_date, snapshot_date::date as snapshot_date,
    row_number() over (partition by actno, upper(trim(maketxt)), upper(trim(modeltxt)), trim(yeartxt), upper(trim(split_part(compname, ':', 1)))
                       order by snapshot_date desc, line_no desc) as rn
  from raw_investigations_rows where not short_row
) where rn = 1 and event_date is not null and event_date <= snapshot_date;

create or replace table core_complaint as
select odino, known_as_of, make, model, model_year,
  coalesce(nullif(component_l1, ''), 'UNKNOWN') as component_l1, component_all, narrative,
  fire_flag, crash_flag, injured > 0 as injury_flag, deaths > 0 as death_flag, injured, deaths, cmpl_type,
  snapshot_date as source_snapshot
from stg_complaints order by odino;
"""


def build(con, raw_dir):
    """Rebuild staging + core from the current raw file set. Raises RawError if raw files no longer match the manifest."""
    bad = R.verify_integrity(raw_dir)
    if bad: raise R.RawError("raw integrity check failed: " + "; ".join(bad))
    entries = R.latest_entries(raw_dir)
    if not any(e["kind"] == "complaints" for e in entries): raise R.RawError("no complaint files in raw")
    for kind in LAYOUTS: _load_kind(con, kind, entries, raw_dir)
    con.execute(STG_SQL.replace("{MIN_YEAR}", str(MIN_MODEL_YEAR)).replace("{AHEAD}", str(MAX_MODEL_YEAR_AHEAD)))
    return con


def fingerprint(con, table):
    """Order-independent content hash of a table (count, sum of row hashes)."""
    cols = [r[0] for r in con.execute(f"describe {table}").fetchall()]
    expr = " || '|' || ".join(f"coalesce(cast({c} as varchar), '')" for c in cols)
    return con.execute(f"select count(*), coalesce(sum(hash({expr}) % 1000000007), 0) from {table}").fetchone()
