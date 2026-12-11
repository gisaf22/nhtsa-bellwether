"""Layouts and frozen settings for the NHTSA data layer.

Column positions are 0-indexed positions in the headerless, tab-delimited NHTSA flat files.
They were verified against CMPL.txt / RCL.txt / INV.txt by killcheck_d46/probe_nhtsa_v2.py
(all OK except one investigation field the layout file could not confirm; this layer does not
use investigations for anything but staging).
Never loaded: VIN, city, state, dealer fields (PII-ish, not needed).
"""
COMPLAINT_COLS = dict(odino=1, maketxt=3, modeltxt=4, yeartxt=5, crash=6, faildate=7, fire=8, injured=9,
                      deaths=10, compdesc=11, datea=15, ldate=16, cdescr=19, cmpl_type=20, prod_type=45)
RECALL_COLS = dict(campno=1, maketxt=2, modeltxt=3, yeartxt=4, compname=6, rcltypecd=10, odate=12, rcdate=15)
INVESTIGATION_COLS = dict(actno=0, maketxt=1, modeltxt=2, yeartxt=3, compname=4, odate=6, campno=8)
LAYOUTS = {"complaints": COMPLAINT_COLS, "recalls": RECALL_COLS, "investigations": INVESTIGATION_COLS}
MIN_FIELDS = {k: max(v.values()) + 1 for k, v in LAYOUTS.items()}
COMPLAINT_MIN_FIELDS = 46  # the real complaint file has 49 fields; position 45 (PROD_TYPE) must exist

BASE_URL = "https://static.nhtsa.gov/odi/ffdd/"
SOURCE_FILES = {   # kind -> remote paths
    "complaints": ["cmpl/COMPLAINTS_RECEIVED_2015-2019.zip", "cmpl/COMPLAINTS_RECEIVED_2020-2024.zip",
                   "cmpl/COMPLAINTS_RECEIVED_2025-2026.zip"],
    "recalls": ["rcl/FLAT_RCL_POST_2010.zip"],
    "investigations": ["inv/FLAT_INV.zip"],
}
KIND_BY_PREFIX = {"COMPLAINTS_RECEIVED": "complaints", "FLAT_RCL": "recalls", "FLAT_INV": "investigations"}

# Columns allowed in core_complaint. Anything else (incident date, recall/investigation fields) is a leakage failure.
CORE_COLUMNS = ["odino", "known_as_of", "make", "model", "model_year", "component_l1", "component_all", "narrative",
                "fire_flag", "crash_flag", "injury_flag", "death_flag", "injured", "deaths", "cmpl_type", "source_snapshot"]
FORBIDDEN_CORE_SUBSTRINGS = ("faildate", "incident", "recall", "campno", "actno", "investigation", "vin")

MIN_MODEL_YEAR, MAX_MODEL_YEAR_AHEAD = 1950, 2   # model year must be <= snapshot year + 2 (9999 = unknown in NHTSA data)
SHRINK_TOLERANCE = 0.01                          # a new build may not lose more than 1% of core rows vs the previous run
