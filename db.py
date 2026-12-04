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
    store = {"white": {}, "black": {}}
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
        for side in ("white", "black"):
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
