"""Synthetic NHTSA-shaped files in the REAL positional layout (49 complaint fields). Fake makes; says nothing about real data."""
import os, random, zipfile
from datetime import date, timedelta
from config import COMPLAINT_COLS, RECALL_COLS, INVESTIGATION_COLS

def fmt(d): return d.strftime("%Y%m%d") if d else ""

def row(cols, n, **v):
    r = [""] * n
    for k, x in v.items(): r[cols[k]] = x
    return "\t".join(r)

def complaint(odino, ld, **kw):
    d = dict(odino=str(odino), maketxt="MAKE01", modeltxt="MODEL01", yeartxt="2018", crash="N", faildate=fmt(ld - timedelta(days=14)),
             fire="N", injured="0", deaths="0", compdesc="ENGINE:GENERAL", datea=fmt(ld), ldate=fmt(ld),
             cdescr="Engine stalled while driving on the highway and the dealer could not reproduce it.", cmpl_type="EVOQ", prod_type="V")
    d.update(kw); return row(COMPLAINT_COLS, 49, **d)

def build_files(out, seed=1, n=3000, end=date(2024, 6, 30), split_year=2020):
    """Returns dict name -> path. Two complaint zips (<=split_year, >split_year), one recall zip, one investigation zip."""
    rng = random.Random(seed); os.makedirs(out, exist_ok=True)
    start = date(2015, 1, 1); span = (end - start).days
    early, late, expect = [], [], dict(valid=0, dup_rows=0, not_vehicle=0, bad_ldate=0, future_ldate=0, bad_model_year=0, short_row=0)
    for i in range(n):
        ld = start + timedelta(days=rng.randrange(span)); o = 10_000_000 + i
        kw = {}
        if i % 11 == 0: kw.update(fire="Y", crash="Y")
        if i % 13 == 0: kw.update(injured="2")
        if i % 29 == 0: kw.update(deaths="1")
        if i % 7 == 0: kw.update(compdesc="ELECTRICAL SYSTEM:WIRING,POWER TRAIN:AUTOMATIC TRANSMISSION")
        if i % 17 == 0: kw.update(cdescr="")
        if i % 5 == 0: kw.update(cdescr="Café smell, “smoke” \U0001F525 from vents\rand then   the dash went dark.", faildate="")
        if i % 19 == 0: kw.update(maketxt=" make02 ", modeltxt="Model02")
        (early if ld.year <= split_year else late).append(complaint(o, ld, **kw)); expect["valid"] += 1
    # duplicate ODINO across the two files: newer LDATE must win
    dup_o = 15_000_000; dup_new = date(2023, 3, 3)
    late.append(complaint(dup_o, dup_new, compdesc="BRAKES:ABS", cdescr="Brakes updated narrative after a later review by NHTSA staff.")); expect["dup_rows"] += 1
    early.append(complaint(dup_o, dup_new, compdesc="BRAKES:ABS", cdescr="Same id, same LDATE in early file, older source row.")) ; expect["dup_rows"] += 1
    # rejects
    for kind, kw in (("not_vehicle", dict(prod_type="T")), ("not_vehicle", dict(prod_type="E")), ("bad_ldate", dict(ldate="20231301")),
                     ("bad_ldate", dict(ldate="")), ("future_ldate", {}), ("bad_model_year", dict(yeartxt="9999")), ("bad_model_year", dict(yeartxt=""))):
        o = 20_000_000 + sum(expect.values()); ld = end + timedelta(days=40) if kind == "future_ldate" else date(2022, 5, 5)
        r = complaint(o, ld, **kw); late.append(r); expect[kind] += 1
    late.append("20999999\tTRUNCATED"); expect["short_row"] += 1
    paths = {}
    def z(name, lines):
        p = os.path.join(out, name); inner = name.replace(".zip", ".txt")
        with zipfile.ZipFile(p, "w") as zf: zf.writestr(inner, ("\n".join(lines) + "\n").encode("utf-8"))
        paths[name] = p
    z("COMPLAINTS_RECEIVED_2015-2020.zip", early); z("COMPLAINTS_RECEIVED_2021-2024.zip", late)
    rcl = [row(RECALL_COLS, 20, campno=f"2{i}V{100+i:06d}"[:2] + "V" + f"{100+i:06d}", maketxt="MAKE01", modeltxt="MODEL01", yeartxt="2018",
               compname="ENGINE:GENERAL", rcltypecd="V", odate=fmt(date(2021, 1, 1) + timedelta(days=40 * i)), rcdate=fmt(date(2021, 2, 1) + timedelta(days=40 * i))) for i in range(5)]
    rcl += [rcl[0]]  # exact duplicate row
    z("FLAT_RCL_POST_2010.zip", rcl)
    z("FLAT_INV.zip", [row(INVESTIGATION_COLS, 12, actno=f"PE21{i:03d}", maketxt="MAKE01", modeltxt="MODEL01", yeartxt="2018", compname="ENGINE", odate=fmt(date(2021, 6, 1) + timedelta(days=30 * i)), campno="") for i in range(3)])
    return paths, expect
