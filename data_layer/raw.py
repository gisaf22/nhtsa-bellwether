"""RAW layer: dated, immutable snapshots of the NHTSA flat files.

raw/<kind>/<YYYY-MM-DD>/<filename>   file bytes exactly as downloaded, chmod 444, never rewritten
raw/manifest.jsonl                   append-only: snapshot_date, kind, filename, sha256, bytes
Same name + same date + same bytes = no-op. Same name + same date + different bytes = error (never edited).
Same bytes as the newest earlier snapshot of that file = skipped (nothing new to store).
"""
import hashlib, json, os, shutil, stat, urllib.request
from datetime import date, datetime, timezone
from config import BASE_URL, SOURCE_FILES, KIND_BY_PREFIX


class RawError(RuntimeError):
    pass


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while b := f.read(1 << 20): h.update(b)
    return h.hexdigest()


def kind_of(filename):
    for prefix, kind in KIND_BY_PREFIX.items():
        if os.path.basename(filename).upper().startswith(prefix): return kind
    raise RawError(f"cannot tell file kind from name: {filename}")


def read_manifest(raw_dir):
    p = os.path.join(raw_dir, "manifest.jsonl")
    if not os.path.exists(p): return []
    with open(p) as f: return [json.loads(l) for l in f if l.strip()]


def latest_entries(raw_dir):
    """Newest manifest entry per file name = the current file set."""
    cur = {}
    for e in read_manifest(raw_dir):
        k = (e["kind"], e["filename"])
        if k not in cur or e["snapshot_date"] >= cur[k]["snapshot_date"]: cur[k] = e
    return sorted(cur.values(), key=lambda e: (e["kind"], e["filename"]))


def entry_path(raw_dir, e):
    return os.path.join(raw_dir, e["kind"], e["snapshot_date"], e["filename"])


def ingest_file(raw_dir, path, snapshot_date, kind=None):
    """Store one file as snapshot `snapshot_date`. Returns 'stored' | 'exists' | 'unchanged'."""
    kind = kind or kind_of(path); name = os.path.basename(path); sd = snapshot_date.isoformat()
    digest = sha256(path)
    dest = os.path.join(raw_dir, kind, sd, name)
    if os.path.exists(dest):
        if sha256(dest) == digest: return "exists"
        raise RawError(f"{dest} already exists with different content; raw snapshots are never edited. Use a new snapshot date.")
    prev = [e for e in read_manifest(raw_dir) if e["kind"] == kind and e["filename"] == name and e["snapshot_date"] < sd]
    if prev and max(prev, key=lambda e: e["snapshot_date"])["sha256"] == digest: return "unchanged"
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    shutil.copyfile(path, dest); os.chmod(dest, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
    with open(os.path.join(raw_dir, "manifest.jsonl"), "a") as f:
        f.write(json.dumps(dict(snapshot_date=sd, kind=kind, filename=name, sha256=digest, bytes=os.path.getsize(dest))) + "\n")
    return "stored"


def ingest_dir(raw_dir, src_dir, snapshot_date):
    out = {}
    for name in sorted(os.listdir(src_dir)):
        try: kind = kind_of(name)
        except RawError: continue
        if name.lower().endswith((".zip", ".txt")): out[name] = ingest_file(raw_dir, os.path.join(src_dir, name), snapshot_date, kind)
    if not out: raise RawError(f"no NHTSA files (COMPLAINTS_RECEIVED*, FLAT_RCL*, FLAT_INV*) found in {src_dir}")
    return out


def fetch(raw_dir, snapshot_date=None, tmp_dir=None, opener=urllib.request.urlopen):
    """Download all source files and store them as today's snapshot. Network needed (not available in the cloud sandbox)."""
    snapshot_date = snapshot_date or datetime.now(timezone.utc).date()
    tmp_dir = tmp_dir or os.path.join(raw_dir, "_tmp"); os.makedirs(tmp_dir, exist_ok=True); out = {}
    for kind, rels in SOURCE_FILES.items():
        for rel in rels:
            tmp = os.path.join(tmp_dir, os.path.basename(rel))
            req = urllib.request.Request(BASE_URL + rel, headers={"User-Agent": "nhtsa-data-layer/1.0"})
            with opener(req, timeout=600) as r, open(tmp, "wb") as f: shutil.copyfileobj(r, f, 1 << 20)
            out[os.path.basename(rel)] = ingest_file(raw_dir, tmp, snapshot_date, kind); os.remove(tmp)
    return out


def verify_integrity(raw_dir):
    """Every current file must still match the manifest hash (raw is never edited). Returns list of problems."""
    bad = []
    for e in latest_entries(raw_dir):
        p = entry_path(raw_dir, e)
        if not os.path.exists(p): bad.append(f"missing {p}")
        elif sha256(p) != e["sha256"]: bad.append(f"hash mismatch {p}")
    return bad
