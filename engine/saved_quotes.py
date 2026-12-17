"""Saved quotes - one JSON file per quote under <repo>/saved_quotes (override: SAVED_QUOTES_DIR)."""
import json, os, re, uuid
from datetime import datetime
from pathlib import Path

_DIR = Path(os.environ.get("SAVED_QUOTES_DIR", Path(__file__).resolve().parent.parent / "saved_quotes"))
_ID = re.compile(r"^[a-f0-9]{12}$")


def _path(qid):
    if not _ID.match(qid or ""):
        raise ValueError("bad id")
    return _DIR / f"{qid}.json"


def save(user, req, summary, name="", note="", qid=None):
    _DIR.mkdir(parents=True, exist_ok=True)
    now = datetime.now().isoformat(timespec="seconds")
    rec = None
    if qid:
        old = get(qid)
        if old and (old["owner"] == user["username"] or user.get("role") == "admin"):
            rec = old
    if rec is None:
        qid = uuid.uuid4().hex[:12]
        rec = {"id": qid, "created": now, "owner": user["username"]}
    rec.update({"updated": now, "name": name or rec.get("name") or req.get("client_name", "Quote"),
                "note": note, "request": req, "summary": summary})
    tmp = _path(rec["id"]).with_suffix(".tmp")
    tmp.write_text(json.dumps(rec, indent=1), encoding="utf-8")
    tmp.replace(_path(rec["id"]))
    return rec


def get(qid):
    try:
        p = _path(qid)
    except ValueError:
        return None
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def list_all(user, all_users=False):
    out = []
    if _DIR.exists():
        for p in _DIR.glob("*.json"):
            try:
                r = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                continue
            if r.get("owner") == user["username"] or (all_users and user.get("role") == "admin"):
                out.append({k: r.get(k) for k in ("id", "created", "updated", "owner", "name", "note", "summary")})
    return sorted(out, key=lambda r: r.get("updated") or "", reverse=True)


def delete(user, qid):
    r = get(qid)
    if not r or not (r["owner"] == user["username"] or user.get("role") == "admin"):
        return False
    _path(qid).unlink()
    return True
