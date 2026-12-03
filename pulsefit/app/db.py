"""Database: plain sqlite3 (standard library). One file, easy to read."""
import os
import sqlite3
from pathlib import Path

# Vercel serverless environment mein read-only issue se bachne ke liye /tmp folder use karein
if os.environ.get("VERCEL"):
    DB_PATH = "/tmp/pulsefit.db"
else:
    BASE_DIR = Path(__file__).resolve().parent.parent
    DB_PATH = str(BASE_DIR / "pulsefit.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS gym   (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS plan  (id INTEGER PRIMARY KEY, name TEXT NOT NULL, monthly_price INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS coach (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL,
    gym_id INTEGER REFERENCES gym(id), api_token TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS member (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL,
    coach_id INTEGER NOT NULL REFERENCES coach(id),
    plan_id INTEGER NOT NULL REFERENCES plan(id),
    home_gym_id INTEGER NOT NULL REFERENCES gym(id),
    joined_on TEXT NOT NULL,                       -- YYYY-MM-DD
    status TEXT NOT NULL DEFAULT 'active');        -- active | cancelled
CREATE TABLE IF NOT EXISTS visit (
    id INTEGER PRIMARY KEY,
    member_id INTEGER NOT NULL REFERENCES member(id),
    gym_id INTEGER NOT NULL REFERENCES gym(id),
    checked_in_at TEXT NOT NULL);                  -- ISO datetime
CREATE TABLE IF NOT EXISTS class_booking (
    id INTEGER PRIMARY KEY,
    member_id INTEGER NOT NULL REFERENCES member(id),
    gym_id INTEGER NOT NULL REFERENCES gym(id),
    class_type TEXT NOT NULL,                      -- yoga, spin, strength ...
    class_at TEXT NOT NULL,
    status TEXT NOT NULL);                         -- booked | attended | cancelled | no_show
CREATE TABLE IF NOT EXISTS risk_score (
    id INTEGER PRIMARY KEY,
    member_id INTEGER NOT NULL REFERENCES member(id),
    calculated_on TEXT NOT NULL,
    score INTEGER,                                 -- NULL for "New" members
    level TEXT NOT NULL,
    reasons TEXT NOT NULL,                         -- JSON list
    metrics TEXT NOT NULL,                         -- JSON object
    suggested_action TEXT NOT NULL,
    upgrade_candidate INTEGER NOT NULL DEFAULT 0,
    UNIQUE (member_id, calculated_on));            -- same-day re-run replaces the row
CREATE INDEX IF NOT EXISTS ix_member_coach ON member(coach_id);
CREATE INDEX IF NOT EXISTS ix_visit_member ON visit(member_id, checked_in_at);
CREATE INDEX IF NOT EXISTS ix_booking_member ON class_booking(member_id, class_at);
"""


def connect(path: str | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(path or os.environ.get("PULSEFIT_DB", DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.commit()