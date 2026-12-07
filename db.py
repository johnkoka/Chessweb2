"""Database layer for Chess Studio.

Uses PostgreSQL when DATABASE_URL is set (Render), otherwise a local SQLite
file (chess_studio.db) so you can still run everything on your own PC.

Isolation rule: every per-user query below is filtered by `username`.
"""
import json
import os
import sqlite3
import threading
from contextlib import contextmanager

DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = "postgresql://" + DATABASE_URL[len("postgres://"):]
USE_PG = bool(DATABASE_URL)

SQLITE_PATH = os.environ.get(
    "SQLITE_PATH",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "chess_studio.db"),
)

_pool = None
_sqlite_lock = threading.Lock()
_init_done = False
_init_lock = threading.Lock()

# Per-request "who is calling" (set by the Flask layer, read by ChessBoardSession).
_request_ctx = threading.local()


def set_request_user(username):
    _request_ctx.user = username or None


def get_request_user():
    return getattr(_request_ctx, "user", None)


if USE_PG:
    import psycopg2
    import psycopg2.pool


def _q(sql):
    return sql if USE_PG else sql.replace("%s", "?")


@contextmanager
def _cursor():
    global _pool
    if USE_PG:
        if _pool is None:
            _pool = psycopg2.pool.ThreadedConnectionPool(1, int(os.environ.get("DB_POOL_MAX", "10")), DATABASE_URL)
        conn = _pool.getconn()
        try:
            cur = conn.cursor()
            yield cur
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            _pool.putconn(conn)
    else:
        with _sqlite_lock:
            conn = sqlite3.connect(SQLITE_PATH, timeout=30)
            try:
                cur = conn.cursor()
                yield cur
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()


SCHEMA = [
    """CREATE TABLE IF NOT EXISTS users (
        username TEXT PRIMARY KEY,
        salt TEXT NOT NULL,
        password_hash TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS repertoires (
        username TEXT NOT NULL,
        side TEXT NOT NULL,
        name TEXT NOT NULL,
        data TEXT NOT NULL,
        PRIMARY KEY (username, side, name)
    )""",
    """CREATE TABLE IF NOT EXISTS theory_notes (
        username TEXT NOT NULL,
        lesson_id TEXT NOT NULL,
        data TEXT NOT NULL,
        PRIMARY KEY (username, lesson_id)
    )""",
    """CREATE TABLE IF NOT EXISTS review_cards (
        username TEXT NOT NULL,
        card_id TEXT NOT NULL,
        side TEXT NOT NULL,
        collection TEXT NOT NULL,
        fen TEXT NOT NULL,
        accepted TEXT NOT NULL,
        line TEXT NOT NULL,
        last_uci TEXT NOT NULL,
        level INTEGER NOT NULL DEFAULT 0,
        due_ts BIGINT NOT NULL DEFAULT 0,
        reps INTEGER NOT NULL DEFAULT 0,
        lapses INTEGER NOT NULL DEFAULT 0,
        last_ts BIGINT NOT NULL DEFAULT 0,
        PRIMARY KEY (username, card_id)
    )""",
    """CREATE TABLE IF NOT EXISTS reminder_settings (
        username TEXT PRIMARY KEY,
        email TEXT NOT NULL DEFAULT '',
        verified INTEGER NOT NULL DEFAULT 0,
        enabled INTEGER NOT NULL DEFAULT 0,
        token TEXT NOT NULL,
        confirm_token TEXT NOT NULL DEFAULT '',
        last_confirm_ts BIGINT NOT NULL DEFAULT 0,
        last_sent_ts BIGINT NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS review_lines (
        username TEXT NOT NULL,
        line_id TEXT NOT NULL,
        side TEXT NOT NULL,
        collection TEXT NOT NULL,
        title TEXT NOT NULL,
        cards TEXT NOT NULL,
        data TEXT NOT NULL,
        PRIMARY KEY (username, line_id)
    )""",
    """CREATE TABLE IF NOT EXISTS review_sync (
        username TEXT PRIMARY KEY,
        digest TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS review_prefs (
        username TEXT PRIMARY KEY,
        daily_limit INTEGER NOT NULL DEFAULT 2
    )""",
    """CREATE TABLE IF NOT EXISTS review_games (
        username TEXT NOT NULL,
        game_key TEXT NOT NULL,
        stage INTEGER NOT NULL DEFAULT 0,
        last_turn BIGINT NOT NULL DEFAULT 0,
        PRIMARY KEY (username, game_key)
    )""",
    """CREATE TABLE IF NOT EXISTS curriculum (
        id INTEGER PRIMARY KEY,
        data TEXT NOT NULL
    )""",
]


def init_db():
    global _init_done
    with _init_lock:
        if _init_done:
            return
        with _cursor() as cur:
            for stmt in SCHEMA:
                cur.execute(stmt)
        for stmt in (
            "ALTER TABLE review_games ADD COLUMN failed INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE review_games ADD COLUMN fail_days INTEGER NOT NULL DEFAULT 1",
            "ALTER TABLE review_games ADD COLUMN streak INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE review_games ADD COLUMN first_ts BIGINT NOT NULL DEFAULT 0",
            "ALTER TABLE review_prefs ADD COLUMN send_hour INTEGER NOT NULL DEFAULT 8",
            "ALTER TABLE review_prefs ADD COLUMN send_days TEXT NOT NULL DEFAULT '0123456'",
            "ALTER TABLE review_prefs ADD COLUMN tz TEXT NOT NULL DEFAULT 'Australia/Sydney'",
            "ALTER TABLE review_prefs ADD COLUMN tz_offset INTEGER NOT NULL DEFAULT 660",
        ):
            try:
                with _cursor() as cur:
                    cur.execute(stmt.replace("ADD COLUMN", "ADD COLUMN IF NOT EXISTS") if USE_PG else stmt)
            except Exception:
                pass  # column already exists
        _init_done = True


# ---------------------------------------------------------------- users
def get_user(username):
    with _cursor() as cur:
        cur.execute(_q("SELECT salt, password_hash FROM users WHERE username = %s"), (username,))
        row = cur.fetchone()
    return {"salt": row[0], "password_hash": row[1]} if row else None


def user_exists(username):
    with _cursor() as cur:
        cur.execute(_q("SELECT 1 FROM users WHERE username = %s"), (username,))
        return cur.fetchone() is not None


def create_user(username, salt, password_hash):
    """Returns False if the username is already taken (atomic)."""
    with _cursor() as cur:
        cur.execute(
            _q("INSERT INTO users (username, salt, password_hash) VALUES (%s, %s, %s) "
               "ON CONFLICT (username) DO NOTHING"),
            (username, salt, password_hash),
        )
        return cur.rowcount == 1


# ---------------------------------------------------------- repertoires
def load_repertoire_store(username):
    store = {"white": {}, "black": {}, "general": {}}
    if not username:
        return store
    with _cursor() as cur:
        cur.execute(_q("SELECT side, name, data FROM repertoires WHERE username = %s"), (username,))
        rows = cur.fetchall()
    for side, name, data in rows:
        if side in store:
            try:
                store[side][name] = json.loads(data)
            except Exception:
                continue
    return store


def save_repertoire_store(username, store):
    """Replace this user's repertoires with `store` in ONE transaction."""
    if not username:
        return False
    with _cursor() as cur:
        cur.execute(_q("DELETE FROM repertoires WHERE username = %s"), (username,))
        for side in ("white", "black", "general"):
            for name, entry in (store.get(side) or {}).items():
                cur.execute(
                    _q("INSERT INTO repertoires (username, side, name, data) VALUES (%s, %s, %s, %s)"),
                    (username, side, name, json.dumps(entry, ensure_ascii=False)),
                )
    return True


# --------------------------------------------------------- theory notes
def load_theory_lessons(username):
    with _cursor() as cur:
        cur.execute(_q("SELECT lesson_id, data FROM theory_notes WHERE username = %s"), (username,))
        rows = cur.fetchall()
    out = {}
    for lesson_id, data in rows:
        try:
            out[lesson_id] = json.loads(data)
        except Exception:
            continue
    return out


def save_theory_lesson(username, lesson_id, highlights, note):
    payload = json.dumps({"highlights": highlights, "note": note}, ensure_ascii=False)
    with _cursor() as cur:
        cur.execute(
            _q("INSERT INTO theory_notes (username, lesson_id, data) VALUES (%s, %s, %s) "
               "ON CONFLICT (username, lesson_id) DO UPDATE SET data = EXCLUDED.data"),
            (username, lesson_id, payload),
        )
    return load_theory_lessons(username)


# ------------------------------------------------------------ curriculum
def load_curriculum():
    with _cursor() as cur:
        cur.execute("SELECT data FROM curriculum WHERE id = 1")
        row = cur.fetchone()
    if not row:
        return None
    try:
        return json.loads(row[0])
    except Exception:
        return None


def save_curriculum(obj):
    payload = json.dumps(obj, ensure_ascii=False)
    with _cursor() as cur:
        cur.execute(
            _q("INSERT INTO curriculum (id, data) VALUES (1, %s) "
               "ON CONFLICT (id) DO UPDATE SET data = EXCLUDED.data"),
            (payload,),
        )


# ------------------------------------------------------- spaced repetition
_CARD_COLS = "card_id, side, collection, fen, accepted, line, last_uci, level, due_ts, reps, lapses"


def _card_row(r):
    return {
        "card_id": r[0], "side": r[1], "collection": r[2], "fen": r[3],
        "accepted": json.loads(r[4]), "line": r[5], "last_uci": r[6],
        "level": r[7], "due_ts": r[8], "reps": r[9], "lapses": r[10],
    }


def get_review_digest(username):
    with _cursor() as cur:
        cur.execute(_q("SELECT digest FROM review_sync WHERE username = %s"), (username,))
        row = cur.fetchone()
    return row[0] if row else None


def set_review_digest(username, digest):
    with _cursor() as cur:
        cur.execute(
            _q("INSERT INTO review_sync (username, digest) VALUES (%s, %s) "
               "ON CONFLICT (username) DO UPDATE SET digest = EXCLUDED.digest"),
            (username, digest),
        )


def review_sync(username, cards, now_ts):
    """Make this user's cards match `cards` {card_id: dict}. Keeps the schedule of
    cards that still exist, adds new ones (due now), removes cards no longer in a repertoire."""
    with _cursor() as cur:
        cur.execute(_q("SELECT card_id FROM review_cards WHERE username = %s"), (username,))
        existing = {r[0] for r in cur.fetchall()}
        new_rows, upd_rows = [], []
        for cid, c in cards.items():
            acc = json.dumps(c["accepted"], ensure_ascii=False)
            if cid in existing:
                upd_rows.append((c["side"], c["collection"], c["fen"], acc, c["line"], c["last_uci"], username, cid))
            else:
                new_rows.append((username, cid, c["side"], c["collection"], c["fen"], acc, c["line"], c["last_uci"], now_ts))
        gone = [(username, cid) for cid in existing if cid not in cards]
        if new_rows:
            cur.executemany(_q(
                "INSERT INTO review_cards (username, card_id, side, collection, fen, accepted, line, last_uci, due_ts) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)"), new_rows)
        if upd_rows:
            cur.executemany(_q(
                "UPDATE review_cards SET side=%s, collection=%s, fen=%s, accepted=%s, line=%s, last_uci=%s "
                "WHERE username=%s AND card_id=%s"), upd_rows)
        if gone:
            cur.executemany(_q("DELETE FROM review_cards WHERE username=%s AND card_id=%s"), gone)


def review_summary(username, now_ts):
    with _cursor() as cur:
        cur.execute(_q(
            "SELECT side, collection, COUNT(*), SUM(CASE WHEN due_ts <= %s THEN 1 ELSE 0 END) "
            "FROM review_cards WHERE username = %s GROUP BY side, collection"), (now_ts, username))
        rows = cur.fetchall()
        cur.execute(_q("SELECT MIN(due_ts) FROM review_cards WHERE username = %s AND due_ts > %s"), (username, now_ts))
        nxt = cur.fetchone()
    cols = [{"side": r[0], "collection": r[1], "total": int(r[2]), "due": int(r[3] or 0)} for r in rows]
    cols.sort(key=lambda c: (c["side"], c["collection"].lower()))
    return {"collections": cols, "next_due_ts": nxt[0] if nxt and nxt[0] is not None else None}


def review_next(username, now_ts, side=None, collection=None, exclude=None):
    sql = "SELECT " + _CARD_COLS + " FROM review_cards WHERE username = %s AND due_ts <= %s"
    args = [username, now_ts]
    if side and collection:
        sql += " AND side = %s AND collection = %s"
        args += [side, collection]
    cnt_sql, cnt_args = sql.replace("SELECT " + _CARD_COLS, "SELECT COUNT(*)", 1), list(args)
    if exclude:
        sql += " AND card_id <> %s"
        args.append(exclude)
    sql += " ORDER BY due_ts ASC LIMIT 1"
    with _cursor() as cur:
        cur.execute(_q(sql), tuple(args))
        row = cur.fetchone()
        cur.execute(_q(cnt_sql), tuple(cnt_args))
        remaining = int(cur.fetchone()[0])
    return (_card_row(row) if row else None), remaining


def review_get(username, card_id):
    with _cursor() as cur:
        cur.execute(_q("SELECT " + _CARD_COLS + " FROM review_cards WHERE username = %s AND card_id = %s"), (username, card_id))
        row = cur.fetchone()
    return _card_row(row) if row else None


def review_update(username, card_id, level, due_ts, reps_add, lapses_add, last_ts):
    with _cursor() as cur:
        cur.execute(_q(
            "UPDATE review_cards SET level=%s, due_ts=%s, reps=reps+%s, lapses=lapses+%s, last_ts=%s "
            "WHERE username=%s AND card_id=%s"), (level, due_ts, reps_add, lapses_add, last_ts, username, card_id))


# ------------------------------------------------------- email reminders
_REM_COLS = "username, email, verified, enabled, token, confirm_token, last_confirm_ts, last_sent_ts"


def _rem_row(r):
    return {"username": r[0], "email": r[1], "verified": bool(r[2]), "enabled": bool(r[3]),
            "token": r[4], "confirm_token": r[5], "last_confirm_ts": r[6], "last_sent_ts": r[7]}


def get_reminder(username):
    with _cursor() as cur:
        cur.execute(_q("SELECT " + _REM_COLS + " FROM reminder_settings WHERE username = %s"), (username,))
        row = cur.fetchone()
    return _rem_row(row) if row else None


def save_reminder(r):
    with _cursor() as cur:
        cur.execute(_q(
            "INSERT INTO reminder_settings (" + _REM_COLS + ") VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (username) DO UPDATE SET email=EXCLUDED.email, verified=EXCLUDED.verified, "
            "enabled=EXCLUDED.enabled, confirm_token=EXCLUDED.confirm_token, "
            "last_confirm_ts=EXCLUDED.last_confirm_ts, last_sent_ts=EXCLUDED.last_sent_ts"),
            (r["username"], r["email"], int(r["verified"]), int(r["enabled"]), r["token"],
             r["confirm_token"], r["last_confirm_ts"], r["last_sent_ts"]))


def reminder_candidates(now_ts, min_gap_s):
    """Verified + enabled users with at least one card due and no email in the last min_gap_s."""
    with _cursor() as cur:
        cur.execute(_q(
            "SELECT r.username, r.email, r.token, COUNT(c.card_id), r.last_sent_ts FROM reminder_settings r "
            "JOIN review_cards c ON c.username = r.username AND c.due_ts <= %s "
            "WHERE r.enabled = 1 AND r.verified = 1 AND r.email <> '' AND r.last_sent_ts <= %s "
            "GROUP BY r.username, r.email, r.token, r.last_sent_ts HAVING COUNT(c.card_id) > 0"),
            (now_ts, now_ts - min_gap_s))
        rows = cur.fetchall()
    return [{"username": r[0], "email": r[1], "token": r[2], "due": int(r[3]), "last_sent_ts": int(r[4] or 0)} for r in rows]


def mark_reminder_sent(username, ts):
    with _cursor() as cur:
        cur.execute(_q("UPDATE reminder_settings SET last_sent_ts = %s WHERE username = %s"), (ts, username))


# ------------------------------------------------------- review lines
def review_replace_lines(username, lines):
    """lines: list of dicts {line_id, side, collection, title, cards:[card ids], data:{...}}"""
    rows = [(username, l["line_id"], l["side"], l["collection"], l["title"],
             json.dumps({"ids": l["cards"], "g": l.get("gkey", ""), "k": l.get("k", 0), "gt": l.get("gtitle", "")}),
             json.dumps(l["data"], ensure_ascii=False)) for l in lines]
    with _cursor() as cur:
        cur.execute(_q("DELETE FROM review_lines WHERE username = %s"), (username,))
        if rows:
            cur.executemany(_q(
                "INSERT INTO review_lines (username, line_id, side, collection, title, cards, data) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)"), rows)


def review_due_card_ids(username, now_ts):
    with _cursor() as cur:
        cur.execute(_q("SELECT card_id FROM review_cards WHERE username = %s AND due_ts <= %s"), (username, now_ts))
        return {r[0] for r in cur.fetchall()}


def review_lines_with_due(username, now_ts, side=None, collection=None):
    with _cursor() as cur:
        cur.execute(_q("SELECT card_id, due_ts, reps FROM review_cards WHERE username = %s"), (username,))
        crow = cur.fetchall()
    due = {r[0] for r in crow if r[1] <= now_ts}
    seen = {r[0] for r in crow if (r[2] or 0) > 0}
    sql = "SELECT line_id, side, collection, title, cards FROM review_lines WHERE username = %s"
    args = [username]
    if side and collection:
        sql += " AND side = %s AND collection = %s"
        args += [side, collection]
    with _cursor() as cur:
        cur.execute(_q(sql), tuple(args))
        rows = cur.fetchall()
    out = []
    for line_id, sd, coll, title, cards in rows:
        meta = json.loads(cards)
        if isinstance(meta, list):
            meta = {"ids": meta, "g": line_id, "k": 0, "gt": title}
        ids = meta.get("ids") or []
        out.append({"line_id": line_id, "side": sd, "collection": coll, "title": title,
                    "gkey": meta.get("g") or line_id, "k": int(meta.get("k") or 0),
                    "gtitle": meta.get("gt") or title,
                    "total": len(ids), "due": sum(1 for c in ids if c in due),
                    "started": any(c in seen for c in ids)})
    return out


def get_daily_limit(username):
    with _cursor() as cur:
        cur.execute(_q("SELECT daily_limit FROM review_prefs WHERE username = %s"), (username,))
        row = cur.fetchone()
    return max(2, min(5, int(row[0]))) if row else 2


def set_daily_limit(username, n):
    with _cursor() as cur:
        cur.execute(
            _q("INSERT INTO review_prefs (username, daily_limit) VALUES (%s, %s) "
               "ON CONFLICT (username) DO UPDATE SET daily_limit = EXCLUDED.daily_limit"),
            (username, int(n)))


def review_get_line(username, line_id):
    with _cursor() as cur:
        cur.execute(_q("SELECT side, collection, title, data, cards FROM review_lines WHERE username = %s AND line_id = %s"),
                    (username, line_id))
        row = cur.fetchone()
    if not row:
        return None
    meta = json.loads(row[4])
    if isinstance(meta, list):
        meta = {"g": line_id, "k": 0}
    return {"side": row[0], "collection": row[1], "title": row[2], "data": json.loads(row[3]),
            "gkey": meta.get("g") or line_id, "k": int(meta.get("k") or 0)}


def get_game_states(username):
    with _cursor() as cur:
        cur.execute(_q("SELECT game_key, stage, last_turn, failed, fail_days, streak, first_ts FROM review_games WHERE username = %s"), (username,))
        return {r[0]: {"stage": int(r[1]), "last_turn": int(r[2]), "failed": int(r[3] or 0),
                       "fail_days": int(r[4] or 1), "streak": int(r[5] or 0), "first_ts": int(r[6] or 0)} for r in cur.fetchall()}


def game_next_due(username, game_key, now_ts):
    """Seconds until the earliest card of this game falls due (None if unknown)."""
    with _cursor() as cur:
        cur.execute(_q("SELECT card_id, due_ts FROM review_cards WHERE username = %s"), (username,))
        due = {r[0]: int(r[1]) for r in cur.fetchall()}
        cur.execute(_q("SELECT line_id, cards FROM review_lines WHERE username = %s"), (username,))
        rows = cur.fetchall()
    ids = []
    for line_id, cards in rows:
        meta = json.loads(cards)
        if isinstance(meta, list):
            meta = {"ids": meta, "g": line_id}
        if (meta.get("g") or line_id) == game_key:
            ids.extend(meta.get("ids") or [])
    ts = [due[c] for c in ids if c in due]
    return (min(ts) - now_ts) if ts else None


def touch_game(username, game_key, now_ts):
    """Remember when a game was first started (so only one new game is introduced per day)."""
    with _cursor() as cur:
        cur.execute(_q("SELECT first_ts FROM review_games WHERE username = %s AND game_key = %s"), (username, game_key))
        row = cur.fetchone()
        if row is None:
            cur.execute(_q("INSERT INTO review_games (username, game_key, stage, last_turn, first_ts) VALUES (%s, %s, 0, 0, %s)"),
                        (username, game_key, int(now_ts)))
        elif not row[0]:
            cur.execute(_q("UPDATE review_games SET first_ts = %s WHERE username = %s AND game_key = %s"),
                        (int(now_ts), username, game_key))


def set_game_state(username, game_key, stage, last_turn, failed=0, fail_days=1, streak=0):
    with _cursor() as cur:
        cur.execute(
            _q("INSERT INTO review_games (username, game_key, stage, last_turn, failed, fail_days, streak) "
               "VALUES (%s, %s, %s, %s, %s, %s, %s) "
               "ON CONFLICT (username, game_key) DO UPDATE SET stage = EXCLUDED.stage, "
               "last_turn = EXCLUDED.last_turn, failed = EXCLUDED.failed, fail_days = EXCLUDED.fail_days, "
               "streak = EXCLUDED.streak"),
            (username, game_key, int(stage), int(last_turn), int(failed), int(fail_days), int(streak)))


def get_prefs(username):
    with _cursor() as cur:
        cur.execute(_q("SELECT daily_limit, send_hour, send_days, tz, tz_offset FROM review_prefs WHERE username = %s"),
                    (username,))
        row = cur.fetchone()
    if not row:
        return {"daily_limit": 2, "send_hour": 8, "send_days": "0123456", "tz": "Australia/Sydney", "tz_offset": 660}
    return {"daily_limit": max(2, min(5, int(row[0]))), "send_hour": int(row[1]), "send_days": row[2],
            "tz": row[3], "tz_offset": int(row[4])}


def set_send_prefs(username, hour, days, tz, tz_offset):
    with _cursor() as cur:
        cur.execute(
            _q("INSERT INTO review_prefs (username, daily_limit, send_hour, send_days, tz, tz_offset) "
               "VALUES (%s, 2, %s, %s, %s, %s) "
               "ON CONFLICT (username) DO UPDATE SET send_hour = EXCLUDED.send_hour, send_days = EXCLUDED.send_days, "
               "tz = EXCLUDED.tz, tz_offset = EXCLUDED.tz_offset"),
            (username, int(hour), days, tz, int(tz_offset)))
