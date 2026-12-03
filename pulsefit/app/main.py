"""Web API (FastAPI). Permissions are enforced HERE, on the server."""
import json
import os
import runpy
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .db import connect, init_db
from .service import recalculate_all

MANAGER_TOKEN = os.environ.get("PULSEFIT_MANAGER_TOKEN", "manager-demo-token")
DEMO_MODE = os.environ.get("PULSEFIT_DEMO", "1") == "1"   # exposes coach tokens for the demo picker
ROOT_DIR = Path(__file__).resolve().parent.parent
STATIC = ROOT_DIR / "static"
RECALC_HOUR = 3   # nightly recalculation at 03:00 server time


def _scheduler_loop():
    """Tiny scheduler: sleep until the next 03:00, recalculate, repeat."""
    while True:
        now = datetime.now()
        nxt = now.replace(hour=RECALC_HOUR, minute=0, second=0, microsecond=0)
        if nxt <= now:
            nxt += timedelta(days=1)
        time.sleep((nxt - now).total_seconds())
        conn = connect()
        try:
            recalculate_all(conn)
        finally:
            conn.close()


@asynccontextmanager
async def lifespan(app):
    conn = connect()
    init_db(conn)
    count = conn.execute("SELECT COUNT(*) FROM member").fetchone()[0]
    conn.close()

    if count == 0:
        seed_file = ROOT_DIR / "seed.py"
        if seed_file.exists():
            runpy.run_path(str(seed_file), run_name="__main__")

    if os.environ.get("PULSEFIT_SCHEDULER", "1") == "1" and not os.environ.get("VERCEL"):
        threading.Thread(target=_scheduler_loop, daemon=True).start()
    yield


app = FastAPI(title="PulseFit Retention Tracker", lifespan=lifespan)


# ---------- database + auth dependencies ----------
def get_db():
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


def current_user(authorization: str = Header(default=""), conn=Depends(get_db)):
    """Token -> who is calling. Coach token = coach, manager token = manager."""
    token = authorization.removeprefix("Bearer ").strip()
    if not token:
        raise HTTPException(401, "Missing token")
    if token == MANAGER_TOKEN:
        return {"role": "manager", "coach_id": None}
    coach = conn.execute("SELECT id, name FROM coach WHERE api_token = ?", (token,)).fetchone()
    if not coach:
        raise HTTPException(401, "Invalid token")
    return {"role": "coach", "coach_id": coach["id"], "name": coach["name"]}


# ---------- helpers ----------
BASE_SQL = """
SELECT m.id, m.name, m.joined_on, m.coach_id, p.name AS plan, g.name AS gym,
       r.score, r.level, r.reasons, r.metrics, r.suggested_action, r.upgrade_candidate, r.calculated_on
FROM member m
JOIN plan p ON p.id = m.plan_id
JOIN gym g ON g.id = m.home_gym_id
LEFT JOIN risk_score r ON r.member_id = m.id
     AND r.calculated_on = (SELECT MAX(calculated_on) FROM risk_score WHERE member_id = m.id)
WHERE m.status = 'active'
"""


def _sort_key(row: dict):
    # High scores first. New members flagged for a check-in sit just under "Medium".
    if row["score"] is not None:
        return -row["score"]
    return -35 if row["reasons"] else 1


def _shape(r, detail=False) -> dict:
    reasons = json.loads(r["reasons"]) if r["reasons"] else []
    item = {"id": r["id"], "name": r["name"], "plan": r["plan"], "gym": r["gym"],
            "score": r["score"], "level": r["level"] or "Unscored",
            # Short text for the phone list: the top 2 reasons only (detail page shows all)
            "reasons": reasons, "reason_text": ", ".join(
                [x["text"] for x in reasons if x["points"] > 0
                 or x["signal"] in ("new_no_visit", "upgrade")][:2]),
            "upgrade_candidate": bool(r["upgrade_candidate"])}
    if detail:
        item.update({"joined_on": r["joined_on"], "calculated_on": r["calculated_on"],
                     "metrics": json.loads(r["metrics"]) if r["metrics"] else {},
                     "suggested_action": r["suggested_action"]})
    return item


# ---------- endpoints ----------
@app.get("/api/members")
def list_members(user=Depends(current_user), conn=Depends(get_db),
                 level: str | None = Query(default=None)):
    """Coach: only their own members. Manager: everyone."""
    sql, args = BASE_SQL, []
    if user["role"] == "coach":
        sql += " AND m.coach_id = ?"
        args.append(user["coach_id"])
    rows = [_shape(r) for r in conn.execute(sql, args)]
    if level:
        rows = [r for r in rows if r["level"].lower() == level.lower()]
    rows.sort(key=lambda r: (_sort_key(r), r["name"]))
    return rows


@app.get("/api/members/{member_id}")
def member_detail(member_id: int, user=Depends(current_user), conn=Depends(get_db)):
    sql, args = BASE_SQL + " AND m.id = ?", [member_id]
    if user["role"] == "coach":
        sql += " AND m.coach_id = ?"      # server-side permission check
        args.append(user["coach_id"])
    r = conn.execute(sql, args).fetchone()
    if not r:
        # 404 (not 403) so a coach cannot even learn that another coach's member exists
        raise HTTPException(404, "Member not found")
    item = _shape(r, detail=True)
    hist = conn.execute("SELECT calculated_on, score FROM risk_score WHERE member_id = ? "
                        "ORDER BY calculated_on DESC LIMIT 12", (member_id,)).fetchall()
    item["score_history"] = [{"date": h["calculated_on"], "score": h["score"]} for h in reversed(hist)]
    return item


@app.post("/api/recalculate")
def recalculate(user=Depends(current_user), conn=Depends(get_db)):
    """Manual trigger. Managers only."""
    if user["role"] != "manager":
        raise HTTPException(403, "Managers only")
    return {"recalculated": recalculate_all(conn)}


@app.get("/api/demo/coaches")
def demo_coaches(conn=Depends(get_db)):
    """DEMO ONLY: lets the phone page pick a coach without a login screen."""
    if not DEMO_MODE:
        raise HTTPException(404, "Not found")
    return [dict(r) for r in conn.execute("SELECT name, api_token AS token FROM coach ORDER BY id")]


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")