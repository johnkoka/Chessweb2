import hashlib
import hmac
import json
import os
import secrets
import threading
from functools import wraps
from flask import Flask, jsonify, render_template_string, request, session as flask_session
import db
import review
from new1 import ChessBoardSession

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY") or secrets.token_hex(32)
if not os.environ.get("FLASK_SECRET_KEY"):
    print("WARNING: FLASK_SECRET_KEY is not set - everyone is logged out on every restart.")
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=bool(os.environ.get("RENDER")),
)
db.init_db()

sessions = {}
room_game_states = {}
sessions_lock = threading.Lock()
theory_lock = threading.Lock()
curriculum_lock = threading.Lock()
users_lock = threading.Lock()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
THEORY_AUTHOR_PIN = os.environ.get("THEORY_AUTHOR_PIN", "2468")

DEFAULT_CURRICULUM = {
    "pawn_structures": {
        "title": "Pawn Structures",
        "lessons": [
            {
                "id": "iqp_structure",
                "title": "Isolated Queen's Pawn (IQP)",
                "stored_moves": "1. d4 d5 2. c4 e6 3. Nc3 Nf6 4. cxd5 exd5 5. Bg5 Be7 6. e3 c6 7. Bd3 O-O 8. Qc2 Nbd7 9. Nf3 Re8 10. O-O",
                "paragraphs": [
                    "An Isolated Queen's Pawn (IQP) arises when White holds a pawn on d4 with no friendly pawns on the c- or e-files. Because neighboring pawns cannot defend it, the d4-pawn must be protected by pieces.",
                    "In return for this long-term structural weakness, the side with the IQP gains open c- and e-files for the rooks, strong outposts on e5 and c5, and dynamic kingside attacking chances.",
                    "When playing with the IQP, avoid unnecessary piece trades and look for a timely d4-d5 break to open lines. When playing against the IQP, blockade the d5-square with a knight and trade down into an endgame."
                ],
            },
            {
                "id": "carlsbad_structure",
                "title": "Carlsbad Structure & Minority Attack",
                "stored_moves": "1. d4 d5 2. c4 e6 3. Nc3 Nf6 4. cxd5 exd5 5. Bg5 Nbd7 6. e3 c6 7. Bd3 Be7 8. Nge2 O-O 9. Qc2 Re8 10. O-O Nf8 11. Rab1",
                "paragraphs": [
                    "The Carlsbad structure features White pawns on a2, b2, d4 against Black pawns on a7, b7, c6, d5. The central tension is fixed, giving both sides clear thematic plans.",
                    "White's classic plan is the queenside minority attack: advancing b2-b4-b5 to provoke ...cxb5 or create a backward c6-pawn target on the half-open c-file.",
                    "Black counters by organizing a kingside attack using the e4 outpost (...Ne4) and bringing pieces over toward White's king before the queenside opens."
                ],
            },
            {
                "id": "maroczy_bind",
                "title": "Maroczy Bind (c4 & e4 Clamp)",
                "stored_moves": "1. e4 c5 2. Nf3 Nc6 3. d4 cxd4 4. Nxd4 g6 5. c4 Bg7 6. Be3 Nf6 7. Nc3 O-O 8. Be2",
                "paragraphs": [
                    "In the Maroczy Bind, White places pawns on c4 and e4 to clamp down on the critical d5-square and restrict Black's central pawn breaks.",
                    "With d5 under firm control, White enjoys a lasting space advantage and can build up calmly with Be2, O-O, Qd2, and Rfd1.",
                    "Black seeks counterplay by preparing the thematic ...b7-b5 or ...f7-f5 breaks, or by targeting White's dark squares."
                ],
            },
        ],
    }
}


def _slug_id(raw_text, fallback="lesson"):
    cleaned = "".join(c.lower() if c.isalnum() else "_" for c in str(raw_text or "").strip())
    while "__" in cleaned:
        cleaned = cleaned.replace("__", "_")
    cleaned = cleaned.strip("_")
    return cleaned[:48] if cleaned else fallback


def _sanitize_curriculum(raw_curr):
    if not isinstance(raw_curr, dict) or not raw_curr:
        return json.loads(json.dumps(DEFAULT_CURRICULUM))

    clean_curr = {}
    for cat_key, cat_val in raw_curr.items():
        if not isinstance(cat_val, dict):
            continue
        clean_key = _slug_id(cat_key, "topic")
        cat_title = str(cat_val.get("title") or clean_key.replace("_", " ").title()).strip()
        raw_lessons = cat_val.get("lessons")
        clean_lessons = []
        if isinstance(raw_lessons, list):
            seen_ids = set()
            for idx, item in enumerate(raw_lessons):
                if not isinstance(item, dict):
                    continue
                title = str(item.get("title") or "").strip()
                if not title:
                    continue
                base_id = _slug_id(item.get("id") or title, f"lesson_{idx + 1}")
                lesson_id = base_id
                suffix = 2
                while lesson_id in seen_ids:
                    lesson_id = f"{base_id}_{suffix}"
                    suffix += 1
                seen_ids.add(lesson_id)

                stored_moves = str(item.get("stored_moves") or "").strip()
                raw_paras = item.get("paragraphs")
                if isinstance(raw_paras, list):
                    paras = [str(p).strip() for p in raw_paras if str(p).strip()]
                elif isinstance(raw_paras, str):
                    paras = [p.strip() for p in raw_paras.splitlines() if p.strip()]
                else:
                    paras = []

                if not paras:
                    paras = ["Lesson content coming soon."]

                clean_lessons.append({
                    "id": lesson_id,
                    "title": title,
                    "stored_moves": stored_moves,
                    "paragraphs": paras,
                })

        if clean_lessons:
            clean_curr[clean_key] = {
                "title": cat_title,
                "lessons": clean_lessons,
            }

    return clean_curr if clean_curr else json.loads(json.dumps(DEFAULT_CURRICULUM))


def _save_curriculum_store(curriculum_obj):
    db.save_curriculum(curriculum_obj)


def _load_or_init_curriculum():
    try:
        data = db.load_curriculum()
    except Exception:
        return json.loads(json.dumps(DEFAULT_CURRICULUM))
    if data is None:
        seeded = json.loads(json.dumps(DEFAULT_CURRICULUM))
        try:
            _save_curriculum_store(seeded)
        except Exception:
            pass
        return seeded
    return _sanitize_curriculum(data)


def _hash_password(password, salt_hex=None):
    salt = bytes.fromhex(salt_hex) if salt_hex else os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120000)
    return salt.hex(), digest.hex()


def _verify_password(password, salt_hex, digest_hex):
    if not salt_hex or not digest_hex:
        return False
    _, candidate_hex = _hash_password(password, salt_hex=salt_hex)
    return hmac.compare_digest(candidate_hex, digest_hex)


def _clean_username(raw_user):
    cleaned = "".join(c for c in str(raw_user or "").strip() if c.isalnum() or c in ("-", "_", "."))
    return cleaned[:32] if len(cleaned) >= 2 else ""


def _current_user():
    uname = flask_session.get("username")
    if not uname:
        return None
    clean = _clean_username(uname)
    if not clean:
        return None
    try:
        return clean if db.user_exists(clean) else None
    except Exception:
        return None


def require_auth_api(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not _current_user():
            return jsonify({"status": "unauthenticated", "message": "Please log in first."}), 401
        return fn(*args, **kwargs)
    return wrapper


def _clean_user_key(raw_user):
    logged = _current_user()
    if logged:
        return logged
    cleaned = "".join(c for c in str(raw_user or "username").strip() if c.isalnum() or c in ("-", "_", "."))
    return cleaned[:48] if cleaned else "username"


def sanitize_room(raw_room):
    if not raw_room:
        return "main"
    cleaned = "".join(c for c in str(raw_room).strip() if c.isalnum() or c in ("-", "_"))
    return cleaned[:32] if cleaned else "main"


def _is_shared_room_request():
    data = _req_data()
    raw_flag = data.get("shared") if "shared" in data else request.args.get("shared", "")
    return str(raw_flag).strip().lower() in ("1", "true", "yes", "on")


def _session_scope_key(raw_room, username=None):
    room_id = sanitize_room(raw_room)
    user = _clean_username(username) if username is not None else _current_user()
    if _is_shared_room_request() and room_id != "main":
        return f"shared:{room_id}", room_id, user
    if user:
        return f"user:{user}:{room_id}", room_id, user
    return f"guest:{room_id}", room_id, None


def _new_game_state_dict():
    return {
        "draw_offer_by": None,
        "draw_declined_by": None,
        "game_outcome": None,
        "action_seq": 0,
    }


def get_session(raw_room, username=None):
    scope_key, room_id, user = _session_scope_key(raw_room, username=username)
    # Tell the session layer WHO is making this request. Repertoire reads/writes
    # use this per-request value, so users sharing a room never touch each other's data.
    db.set_request_user(user)
    with sessions_lock:
        if scope_key not in sessions:
            sessions[scope_key] = ChessBoardSession(username=user)
        if scope_key not in room_game_states:
            room_game_states[scope_key] = _new_game_state_dict()
        return sessions[scope_key], scope_key


def _reset_room_game_state_unlocked(scope_key):
    room_game_states[scope_key] = _new_game_state_dict()


def _req_data():
    return request.get_json(silent=True) or {}


def _base_payload(session, scope_key, status="ok", message=""):
    payload = session.to_payload(status=status)
    display_room = scope_key.split(":")[-1] if ":" in str(scope_key) else scope_key
    payload["room"] = display_room
    payload["repertoires"] = session.list_repertoires()
    payload["staged_collection_count"] = len(getattr(session, "staged_collection_games", []) or [])
    with sessions_lock:
        gstate = room_game_states.setdefault(scope_key, _new_game_state_dict())
        payload["draw_offer_by"] = gstate.get("draw_offer_by")
        payload["draw_declined_by"] = gstate.get("draw_declined_by")
        payload["game_outcome"] = dict(gstate["game_outcome"]) if isinstance(gstate.get("game_outcome"), dict) else None
        payload["game_action_seq"] = int(gstate.get("action_seq") or 0)
    if message:
        payload["message"] = message
    return payload


@app.route("/auth_status")
def auth_status():
    user = _current_user()
    return jsonify({"authenticated": bool(user), "username": user or ""})


@app.route("/register", methods=["POST"])
def register():
    data = _req_data()
    username = _clean_username(data.get("username"))
    password = str(data.get("password") or "")

    if not username:
        return jsonify({"status": "error", "message": "Username must be at least 2 characters (letters, numbers, _, -, .)."}), 400
    if len(password) < 4:
        return jsonify({"status": "error", "message": "Password must be at least 4 characters."}), 400

    salt_hex, digest_hex = _hash_password(password)
    if not db.create_user(username, salt_hex, digest_hex):
        return jsonify({"status": "error", "message": "That account name already exists. Please log in instead."}), 409

    flask_session["username"] = username
    return jsonify({"status": "ok", "authenticated": True, "username": username, "message": f"Account created for {username}."})


@app.route("/login", methods=["POST"])
def login():
    data = _req_data()
    username = _clean_username(data.get("username"))
    password = str(data.get("password") or "")

    if not username or not password:
        return jsonify({"status": "error", "message": "Please enter both username and password."}), 400

    record = db.get_user(username)
    if not record or not _verify_password(password, record.get("salt"), record.get("password_hash")):
        return jsonify({"status": "error", "message": "Invalid username or password."}), 401

    flask_session["username"] = username
    return jsonify({"status": "ok", "authenticated": True, "username": username, "message": f"Welcome back, {username}."})


@app.route("/logout", methods=["POST"])
def logout():
    flask_session.pop("username", None)
    return jsonify({"status": "ok", "authenticated": False, "username": ""})


@app.route("/")
def index():
    logged_in_user = _current_user() or ""
    session, scope_key = get_session(request.args.get("room", "main"), username=logged_in_user)
    payload = _base_payload(session, scope_key)
    return render_template_string(HTML_TEMPLATE, initial_state=payload, logged_in_user=logged_in_user)


@app.route("/state")
@require_auth_api
def state():
    session, room_id = get_session(request.args.get("room", "main"))
    return jsonify(_base_payload(session, room_id))


@app.route("/game_action", methods=["POST"])
@require_auth_api
def game_action():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    action = str(data.get("action") or "").strip().lower()
    side = str(data.get("side") or "w").strip().lower()
    if side not in ("w", "b"):
        side = "w"

    msg = ""
    with sessions_lock:
        gstate = room_game_states.setdefault(room_id, _new_game_state_dict())
        gstate["action_seq"] = int(gstate.get("action_seq") or 0) + 1

        if action == "offer_draw":
            if not gstate.get("game_outcome"):
                gstate["draw_offer_by"] = side
                gstate["draw_declined_by"] = None
                msg = f"{'White' if side == 'w' else 'Black'} offered a draw."

        elif action == "accept_draw":
            if not gstate.get("game_outcome"):
                gstate["draw_offer_by"] = None
                gstate["draw_declined_by"] = None
                gstate["game_outcome"] = {
                    "result": "1/2-1/2",
                    "winner": None,
                    "reason": "Game drawn by agreement",
                }
                msg = "Draw accepted. Game drawn (1/2-1/2)."

        elif action == "decline_draw":
            if not gstate.get("game_outcome"):
                gstate["draw_offer_by"] = None
                gstate["draw_declined_by"] = side
                msg = f"{'White' if side == 'w' else 'Black'} declined the draw offer."

        elif action == "resign":
            if not gstate.get("game_outcome"):
                gstate["draw_offer_by"] = None
                gstate["draw_declined_by"] = None
                winner = "b" if side == "w" else "w"
                res_code = "0-1" if side == "w" else "1-0"
                reason = "White resigned — Black wins" if side == "w" else "Black resigned — White wins"
                gstate["game_outcome"] = {
                    "result": res_code,
                    "winner": winner,
                    "reason": reason,
                }
                msg = f"{reason} ({res_code})."

        elif action == "reset_game":
            room_game_states[room_id] = _new_game_state_dict()
            msg = "Game state reset."

    return jsonify(_base_payload(session, room_id, status="game_action_updated", message=msg))


@app.route("/theory_curriculum", methods=["GET"])
@require_auth_api
def get_theory_curriculum():
    with curriculum_lock:
        curr = _load_or_init_curriculum()
    return jsonify({"status": "ok", "curriculum": curr})


@app.route("/verify_author_pin", methods=["POST"])
@require_auth_api
def verify_author_pin():
    data = _req_data()
    pin = str(data.get("pin", "")).strip()
    if pin and pin == str(THEORY_AUTHOR_PIN):
        return jsonify({"status": "ok", "authorized": True})
    return jsonify({"status": "unauthorized", "authorized": False, "message": "Invalid author PIN."}), 403


@app.route("/save_theory_curriculum", methods=["POST"])
@require_auth_api
def save_theory_curriculum():
    data = _req_data()
    pin = str(data.get("pin", "")).strip()
    if not pin or pin != str(THEORY_AUTHOR_PIN):
        return jsonify({"status": "unauthorized", "message": "Author PIN required to edit lessons."}), 403

    incoming = data.get("curriculum")
    with curriculum_lock:
        clean_curr = _sanitize_curriculum(incoming)
        _save_curriculum_store(clean_curr)

    return jsonify({"status": "saved", "curriculum": clean_curr, "message": "Curriculum saved."})


@app.route("/theory_data", methods=["GET"])
@require_auth_api
def get_theory_data():
    user_key = _current_user()  # always the logged-in account, never a client-supplied name
    lessons = db.load_theory_lessons(user_key)
    return jsonify({"status": "ok", "user": user_key, "lessons": lessons})


@app.route("/save_theory_data", methods=["POST"])
@require_auth_api
def save_theory_data():
    data = _req_data()
    user_key = _current_user()  # always the logged-in account
    lesson_id = str(data.get("lesson_id", "")).strip()
    highlights = data.get("highlights", [])
    note = str(data.get("note", ""))

    if not lesson_id:
        return jsonify({"status": "error", "message": "Missing lesson_id"}), 400

    clean_highlights = []
    if isinstance(highlights, list):
        for idx, h in enumerate(highlights):
            if isinstance(h, dict):
                hid = str(h.get("id") or f"hl_{idx}_{h.get('para_idx', 0)}_{h.get('start', 0)}_{h.get('end', 0)}")
                try:
                    para_idx = int(h.get("para_idx", 0))
                    start = int(h.get("start", 0))
                    end = int(h.get("end", 0))
                except (TypeError, ValueError):
                    continue
                col = str(h.get("color", "#facc15")).strip() or "#facc15"
                if end > start >= 0 and para_idx >= 0:
                    clean_highlights.append({
                        "id": hid,
                        "para_idx": para_idx,
                        "start": start,
                        "end": end,
                        "color": col,
                    })

    user_lessons = db.save_theory_lesson(user_key, lesson_id, clean_highlights, note)

    return jsonify({"status": "saved", "user": user_key, "lessons": user_lessons})


@app.route("/set_free_edit_mode", methods=["POST"])
@require_auth_api
def set_free_edit_mode():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    ok, msg = session.set_free_edit_mode(bool(data.get("enabled", False)))
    return jsonify(_base_payload(session, room_id, status="mode_updated" if ok else "mode_error", message=msg))


@app.route("/set_position", methods=["POST"])
@require_auth_api
def set_position():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    ok, msg = session.apply_custom_position(
        board_map=data.get("board"),
        fen_str=data.get("fen", ""),
        turn=data.get("turn", "w"),
    )
    if ok:
        with sessions_lock:
            _reset_room_game_state_unlocked(room_id)
        session.evaluate_position(depth=10, movetime=0.1)
    return jsonify(_base_payload(session, room_id, status="position_set" if ok else "position_error", message=msg))


@app.route("/save_game_changes", methods=["POST"])
@require_auth_api
def save_game_changes():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    session.board_flipped = bool(data.get("flipped"))
    ok, msg = session.save_changes_to_open_game(game_title=data.get("game_title", ""))
    return jsonify(_base_payload(session, room_id, status="game_saved" if ok else "game_save_error", message=msg))


@app.route("/delete_move", methods=["POST"])
@require_auth_api
def delete_move():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    ok, msg = session.delete_move_subtree(node_id=data.get("node_id"))
    if ok:
        session.evaluate_position(depth=10, movetime=0.1)
    return jsonify(_base_payload(session, room_id, status="move_deleted" if ok else "move_delete_error", message=msg))


@app.route("/move", methods=["POST"])
@require_auth_api
def move():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    ok = session.play_move(data.get("move", ""))
    if ok:
        with sessions_lock:
            gstate = room_game_states.setdefault(room_id, _new_game_state_dict())
            gstate["draw_offer_by"] = None
            gstate["draw_declined_by"] = None
        session.evaluate_position(depth=10, movetime=0.1)
    return jsonify(_base_payload(session, room_id, status="ok" if ok else "illegal"))


@app.route("/repertoire_move", methods=["POST"])
@require_auth_api
def repertoire_move():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    auto_reply = bool(data.get("auto_reply", True))
    result = session.practice_repertoire_move(data.get("move", ""), auto_reply=auto_reply)
    if result.get("ok"):
        session.evaluate_position(depth=10, movetime=0.1)
    payload = _base_payload(
        session,
        room_id,
        status=result.get("status", "ok"),
        message=result.get("message", ""),
    )
    payload["repertoire_ok"] = bool(result.get("ok"))
    payload["reply_san"] = result.get("reply_san", "")
    payload["reply_spoken"] = result.get("reply_spoken", "")
    payload["at_branch_end"] = bool(result.get("at_branch_end", False))
    payload["has_more_branches"] = bool(result.get("has_more_branches", False))
    if result.get("revert_from"):
        payload["revert_from"] = result["revert_from"]
    if result.get("revert_to"):
        payload["revert_to"] = result["revert_to"]
    return jsonify(payload)


@app.route("/auto_reply", methods=["POST"])
@require_auth_api
def auto_reply_now():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    result = session.trigger_auto_response_from_current_position()
    if result.get("ok"):
        session.evaluate_position(depth=10, movetime=0.1)
    payload = _base_payload(
        session,
        room_id,
        status=result.get("status", "ok"),
        message=result.get("message", ""),
    )
    payload["repertoire_ok"] = bool(result.get("ok"))
    payload["reply_san"] = result.get("reply_san", "")
    payload["reply_spoken"] = result.get("reply_spoken", "")
    payload["at_branch_end"] = bool(result.get("at_branch_end", False))
    payload["has_more_branches"] = bool(result.get("has_more_branches", False))
    return jsonify(payload)


@app.route("/next_branch", methods=["POST"])
@require_auth_api
def next_branch():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    result = session.step_to_next_branch()
    if result.get("ok"):
        session.evaluate_position(depth=10, movetime=0.1)
    payload = _base_payload(
        session,
        room_id,
        status=result.get("status", "ok"),
        message=result.get("message", ""),
    )
    payload["branch_ok"] = bool(result.get("ok"))
    payload["spoken"] = result.get("spoken", "")
    payload["reply_san"] = result.get("reply_san", "")
    payload["reply_spoken"] = result.get("reply_spoken", "")
    payload["at_branch_end"] = bool(result.get("at_branch_end", False))
    return jsonify(payload)


@app.route("/jump_node", methods=["POST"])
@require_auth_api
def jump_node():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    ok = session.jump_to_node(data.get("node_id", ""))
    return jsonify(_base_payload(session, room_id, status="jumped_node" if ok else "invalid_node"))


@app.route("/promote_branch", methods=["POST"])
@require_auth_api
def promote_branch():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    ok = session.promote_branch(data.get("node_id", ""))
    msg = "Branch promoted to main line." if ok else "Could not promote branch."
    return jsonify(_base_payload(session, room_id, status="promoted" if ok else "promote_error", message=msg))


@app.route("/stockfish_move", methods=["POST"])
@require_auth_api
def stockfish_move():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    ok = session.play_stockfish_move(depth=12, movetime=0.2)
    if ok:
        session.evaluate_position(depth=10, movetime=0.1)
    return jsonify(_base_payload(session, room_id, status="sf_moved" if ok else "no_engine"))


@app.route("/eval", methods=["POST"])
@require_auth_api
def eval_pos():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    session.evaluate_position(depth=14, movetime=0.2)
    return jsonify(_base_payload(session, room_id, status="evaluated"))


@app.route("/save_note", methods=["POST"])
@require_auth_api
def save_note():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    ok, msg = session.save_current_note(data.get("note", ""))
    return jsonify(_base_payload(session, room_id, status="note_saved" if ok else "note_error", message=msg))


@app.route("/add_to_collection", methods=["POST"])
@require_auth_api
def add_to_collection():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    side = data.get("side")
    name = data.get("name")
    game_title = data.get("game_title")
    standalone = bool(data.get("standalone"))
    session.board_flipped = bool(data.get("flipped"))
    ok, msg = session.add_current_game_to_collection(side=side, name=name, game_title=game_title, standalone=standalone)
    return jsonify(_base_payload(session, room_id, status="col_added" if ok else "col_error", message=msg))


@app.route("/create_collection", methods=["POST"])
@require_auth_api
def create_collection():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    session.board_flipped = bool(data.get("flipped"))
    ok, msg = session.create_collection(data.get("side"), data.get("name"), data.get("game_title") or "")
    return jsonify(_base_payload(session, room_id, status="col_added" if ok else "col_error", message=msg))


@app.route("/save_entire_collection", methods=["POST"])
@require_auth_api
def save_entire_collection():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    side = data.get("side")
    name = data.get("name")
    session.board_flipped = bool(data.get("flipped"))
    ok, msg = session.save_entire_pgn_collection(side=side, name=name)
    return jsonify(_base_payload(session, room_id, status="col_bulk_saved" if ok else "col_error", message=msg))


@app.route("/save_repertoire", methods=["POST"])
@require_auth_api
def save_repertoire():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    ok, msg = session.save_repertoire(data.get("side", ""), data.get("name", ""), game_title=data.get("game_title", ""))
    return jsonify(_base_payload(session, room_id, status="rep_saved" if ok else "rep_error", message=msg))


@app.route("/load_repertoire", methods=["POST"])
@require_auth_api
def load_repertoire():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    ok, msg = session.load_repertoire(data.get("side", "white"), data.get("name", ""))
    return jsonify(_base_payload(session, room_id, status="rep_loaded" if ok else "rep_error", message=msg))


@app.route("/move_collection", methods=["POST"])
@require_auth_api
def move_collection():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    ok, msg = session.move_collection(data.get("from_side", ""), data.get("name", ""), data.get("to_side", ""))
    return jsonify(_base_payload(session, room_id, status="rep_moved" if ok else "rep_error", message=msg))


@app.route("/delete_repertoire", methods=["POST"])
@require_auth_api
def delete_repertoire():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    ok, msg = session.delete_repertoire(data.get("side", "white"), data.get("name", ""))
    return jsonify(_base_payload(session, room_id, status="rep_deleted" if ok else "rep_error", message=msg))


@app.route("/export_pgn", methods=["POST"])
@require_auth_api
def export_pgn():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    scope = str(data.get("scope") or "single").strip().lower()
    if scope == "collection":
        pgn_str = session.export_collection_pgn()
        msg = "Entire collection PGN exported."
    else:
        pgn_str = session.export_pgn(
            event_name=data.get("event", "Chess Studio Line"),
            white_name=data.get("white", "White"),
            black_name=data.get("black", "Black"),
        )
        msg = "Current game/line PGN exported."
    payload = _base_payload(session, room_id, status="pgn_exported", message=msg)
    payload["pgn"] = pgn_str
    payload["export_scope"] = scope
    return jsonify(payload)


@app.route("/import_pgn", methods=["POST"])
@require_auth_api
def import_pgn():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    ok, msg = session.import_pgn(data.get("pgn", ""))
    return jsonify(_base_payload(session, room_id, status="pgn_imported" if ok else "pgn_error", message=msg))


@app.route("/select_pgn_game", methods=["POST"])
@require_auth_api
def select_pgn_game():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    ok, msg = session.select_pgn_game(data.get("game_index", 0))
    return jsonify(_base_payload(session, room_id, status="pgn_game_selected" if ok else "pgn_error", message=msg))


@app.route("/step_back", methods=["POST"])
@require_auth_api
def step_back():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    session.step_backward()
    return jsonify(_base_payload(session, room_id, status="stepped_back"))


@app.route("/step_forward", methods=["POST"])
@require_auth_api
def step_forward():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    session.step_forward()
    return jsonify(_base_payload(session, room_id, status="stepped_forward"))


@app.route("/jump_start", methods=["POST"])
@require_auth_api
def jump_start():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    session.jump_to_start()
    return jsonify(_base_payload(session, room_id, status="jumped_start"))


@app.route("/jump_end", methods=["POST"])
@require_auth_api
def jump_end():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    session.jump_to_end()
    return jsonify(_base_payload(session, room_id, status="jumped_end"))


@app.route("/jump_move", methods=["POST"])
@require_auth_api
def jump_move():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    session.jump_to_index(data.get("index", 0))
    return jsonify(_base_payload(session, room_id, status="jumped_move"))


@app.route("/reset", methods=["POST"])
@require_auth_api
def reset():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    session.reset_board()
    with sessions_lock:
        _reset_room_game_state_unlocked(room_id)
    return jsonify(_base_payload(session, room_id, status="reset"))


HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Chess Studio — Slice 3</title>
  <style>
    :root {
      --bg: #0f1216;
      --panel: #171c23;
      --panel-2: #202731;
      --border: #2e3846;
      --text: #eef2f7;
      --muted: #98a5b8;
      --accent: #3b82f6;
      --branch-bg: #182230;
      --branch-border: #38bdf8;
      --light: #ebecd0;
      --dark: #779556;
      --last-move: rgba(246, 246, 105, 0.55);
      --selected: rgba(59, 130, 246, 0.45);
      --sq-marker: rgba(251, 146, 60, 0.58);
      --invalid-sq: rgba(239, 68, 68, 0.68);
      --board-size: 640px;
      --board-card-pad-x: 12px;
      --eval-col-w: 28px;
      --eval-gap: 6px;
      --side-actions-w: auto;
      --side-actions-gap: 2px;
      --page-pad-x: 14px;
      --panel-gap: 4px;
    }

    * { box-sizing: border-box; }

    body {
      margin: 0;
      padding: 8px var(--page-pad-x) 12px;
      background: var(--bg);
      color: var(--text);
      font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      overflow-x: hidden;
    }

    .auth-gate-backdrop {
      display: none;
      position: fixed;
      inset: 0;
      width: 100vw;
      height: 100vh;
      z-index: 250;
      background: radial-gradient(circle at top, #1b2432 0%, #0d1015 70%);
      align-items: center;
      justify-content: center;
      padding: 16px;
    }

    body.auth-required .auth-gate-backdrop {
      display: flex;
    }

    body.auth-required .workspace {
      visibility: hidden;
      pointer-events: none;
    }

    .auth-card {
      width: 100%;
      max-width: 390px;
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 22px 20px;
      box-shadow: 0 24px 60px rgba(0, 0, 0, 0.85);
    }

    .auth-brand {
      font-size: 1.2rem;
      font-weight: 800;
      margin-bottom: 4px;
      color: var(--text);
    }

    .auth-sub {
      font-size: 0.82rem;
      color: var(--muted);
      margin-bottom: 14px;
      line-height: 1.4;
    }

    .auth-tabs {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 6px;
      margin-bottom: 14px;
    }

    .auth-tab-btn {
      padding: 8px 10px;
      font-weight: 600;
      border-radius: 7px;
    }

    .auth-tab-btn.active {
      background: var(--accent);
      border-color: var(--accent);
      color: #fff;
    }

    .auth-field {
      margin-bottom: 10px;
    }

    .auth-field label {
      display: block;
      font-size: 0.76rem;
      font-weight: 600;
      color: var(--muted);
      margin-bottom: 4px;
    }

    .auth-field input {
      width: 100%;
      padding: 8px 10px;
      font-size: 0.88rem;
    }

    .auth-error {
      min-height: 18px;
      font-size: 0.78rem;
      color: #fca5a5;
      margin-bottom: 8px;
      line-height: 1.35;
    }

    .auth-submit-btn {
      width: 100%;
      padding: 10px 12px;
      font-size: 0.92rem;
      font-weight: 700;
    }

    .workspace {
      position: relative;
      width: 100%;
      min-height: calc(100vh - 20px);
    }

    .board-center-stage {
      width: 100%;
      display: flex;
      justify-content: center;
    }

    .board-anchor {
      position: relative;
      width: var(--board-size);
      max-width: calc(100vw - 28px);
    }

    .board-card {
      width: 100%;
      margin-bottom: 0;
      padding: 10px var(--board-card-pad-x);
    }

    .board-shell {
      position: relative;
      width: 100%;
    }

    .side-board-actions {
      position: absolute;
      top: 0;
      bottom: 0;
      right: calc(100% + var(--eval-gap) + var(--eval-col-w) + var(--side-actions-gap));
      width: var(--side-actions-w);
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      align-items: flex-end;
      padding: 2px 0;
    }

    .side-action-btn {
      width: auto;
      min-width: 0;
      padding: 6px 8px;
      font-size: 0.76rem;
      font-weight: 600;
      line-height: 1.15;
      text-align: center;
      white-space: nowrap;
    }

    .side-action-btn.two-line {
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      gap: 1px;
      padding: 6px 8px;
    }

    .rook-widget {
      display: none;
      position: fixed;
      left: 12px;
      top: 18px;
      width: clamp(240px, 24vw, 370px);
      height: clamp(440px, calc(100vh - 36px), 660px);
      z-index: 16;
      cursor: grab;
      user-select: none;
      touch-action: none;
      filter: drop-shadow(0 12px 24px rgba(0, 0, 0, 0.55));
    }

    .rook-widget.dragging {
      cursor: grabbing;
    }

    body:not(.landing-mode):not(.game-mode):not(.theory-mode) .rook-widget.analysis-rook {
      display: block;
    }

    body.game-mode .rook-widget.game-side-rook {
      display: block;
      top: 18px;
      width: clamp(240px, 24vw, 370px);
      height: clamp(440px, calc(100vh - 36px), 660px);
      z-index: 18;
    }

    body.game-mode .rook-widget.game-side-rook.left-rook {
      left: 12px;
    }

    body.game-mode .rook-widget.game-side-rook.right-rook {
      right: 12px;
      left: auto;
    }

    body.game-mode.menu-open .rook-widget.game-side-rook {
      display: none !important;
    }

    @media (max-width: 1420px) {
      .rook-widget {
        display: none !important;
      }
    }

    .rook-svg {
      width: 100%;
      height: 100%;
      display: block;
      overflow: visible;
    }

    .rook-part {
      fill: #1b222c;
      stroke: #475569;
      stroke-width: 3;
      cursor: pointer;
      transition: fill 0.15s ease, stroke 0.15s ease;
    }

    .rook-part:hover {
      fill: #263242;
      stroke: #60a5fa;
    }

    .rook-part.auto-mode-active {
      fill: #172a3a;
      stroke: #38bdf8;
    }

    .rook-part.voice-mode-active {
      fill: #143326;
      stroke: #22c55e;
    }

    .rook-label {
      fill: #e2e8f0;
      font-size: 16px;
      font-weight: 700;
      text-anchor: middle;
      dominant-baseline: central;
      pointer-events: none;
      letter-spacing: 0.01em;
    }

    .rook-widget.game-side-rook.castle-locked .rook-part {
      stroke: #334155;
      opacity: 0.78;
    }

    .rook-widget.game-side-rook.castle-unlocked .rook-part {
      stroke: #38bdf8;
    }

    .rook-widget.game-side-rook.dragging-castle {
      z-index: 160;
      cursor: grabbing;
      opacity: 0.94;
      filter: drop-shadow(0 18px 34px rgba(0, 0, 0, 0.78));
    }

    .board.castle-drop-target {
      box-shadow: 0 0 0 3px #38bdf8, 0 0 24px rgba(56, 189, 248, 0.45);
    }

    .eval-wrap {
      position: absolute;
      top: 0;
      bottom: 0;
      right: calc(100% + var(--eval-gap));
      width: var(--eval-col-w);
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 4px;
    }

    .eval-bar {
      width: 14px;
      flex: 1;
      min-height: 220px;
      background: #1d222a;
      border: 1px solid var(--border);
      border-radius: 4px;
      overflow: hidden;
      display: flex;
      flex-direction: column;
      justify-content: flex-end;
    }

    .eval-bar.flipped {
      justify-content: flex-start;
    }

    .eval-white {
      width: 100%;
      background: #f4f6f9;
      transition: height 0.2s ease;
    }

    .eval-label {
      font-size: 0.72rem;
      color: var(--muted);
      font-weight: 600;
      white-space: nowrap;
    }

    .board {
      width: 100%;
      aspect-ratio: 1 / 1;
      display: grid;
      grid-template-columns: repeat(8, 1fr);
      grid-template-rows: repeat(8, 1fr);
      border: 2px solid var(--border);
      border-radius: 6px;
      overflow: hidden;
      user-select: none;
    }

    .side-col {
      position: fixed;
      top: 8px;
      left: calc(50vw + (var(--board-size) / 2) + var(--board-card-pad-x) + var(--panel-gap));
      right: var(--page-pad-x);
      max-height: calc(100vh - 20px);
      overflow-y: auto;
      z-index: 10;
    }

    body.panels-hidden .side-col {
      display: none !important;
    }

    @media (max-width: 1260px) {
      .side-col {
        position: static;
        left: auto;
        right: auto;
        width: 100%;
        max-width: calc(var(--board-size) + (var(--board-card-pad-x) * 2));
        max-height: none;
        overflow-y: visible;
        margin: 10px auto 0;
      }
    }

    @media (max-width: 720px) {
      :root {
        --board-size: calc(100vw - 132px);
        --side-actions-w: auto;
      }

      .board-card {
        padding: 8px var(--board-card-pad-x);
      }
    }

    .side-col .card {
      padding: 8px 10px;
      margin-bottom: 7px;
    }

    .side-col .card:last-child {
      margin-bottom: 0;
    }

    .card {
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 12px;
      margin-bottom: 12px;
    }

    .header-bar {
      display: flex;
      justify-content: space-between;
      align-items: center;
      margin-bottom: 5px;
      gap: 6px;
      flex-wrap: wrap;
    }

    .sq {
      position: relative;
      display: flex;
      align-items: center;
      justify-content: center;
      font-size: clamp(1.75rem, 4.6vw, 3.85rem);
      cursor: pointer;
    }

    .sq.light { background: var(--light); color: #181818; }
    .sq.dark { background: var(--dark); color: #181818; }

    .sq.last-move::after {
      content: "";
      position: absolute;
      inset: 0;
      background: var(--last-move);
      pointer-events: none;
    }

    .sq.marked-sq {
      box-shadow: inset 0 0 0 4px #ea580c;
    }

    .sq.marked-sq::before {
      content: "";
      position: absolute;
      inset: 0;
      background: var(--sq-marker);
      pointer-events: none;
      z-index: 1;
    }

    .sq.invalid-sq {
      box-shadow: inset 0 0 0 4px #dc2626;
    }

    .sq.invalid-sq::before {
      content: "";
      position: absolute;
      inset: 0;
      background: var(--invalid-sq);
      pointer-events: none;
      z-index: 2;
    }

    .hintdot{position:absolute;left:50%;top:50%;width:30%;height:30%;transform:translate(-50%,-50%);border-radius:50%;background:rgba(20,20,20,.3);pointer-events:none;z-index:4}.hintdot.occ{width:88%;height:88%;background:transparent;border:5px solid rgba(20,20,20,.3);box-sizing:border-box}
    .sq.selected:not(.marked-sq):not(.invalid-sq)::before {
      content: "";
      position: absolute;
      inset: 0;
      background: var(--selected);
      pointer-events: none;
    }

    .piece { position: relative; z-index: 3; line-height: 1; }

    .king-outcome-badge {
      position: absolute;
      top: 4px;
      right: 4px;
      z-index: 5;
      width: 20px;
      height: 20px;
      border-radius: 999px;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      font-size: 0.76rem;
      line-height: 1;
      pointer-events: none;
      box-shadow: 0 2px 6px rgba(0, 0, 0, 0.55);
      border: 1.5px solid #ffffff;
    }

    .king-outcome-badge.win {
      background: #16a34a;
      color: #ffffff;
    }

    .king-outcome-badge.loss {
      background: #dc2626;
      color: #ffffff;
    }

    .coord-left {
      position: absolute;
      top: 3px;
      left: 4px;
      z-index: 4;
      font-size: 0.7rem;
      font-weight: 700;
      line-height: 1;
      letter-spacing: 0.01em;
      pointer-events: none;
    }

    .coord-bottom {
      position: absolute;
      bottom: 3px;
      right: 4px;
      z-index: 4;
      font-size: 0.7rem;
      font-weight: 700;
      line-height: 1;
      letter-spacing: 0.01em;
      pointer-events: none;
    }

    .sq.light .coord-left,
    .sq.light .coord-bottom {
      color: #4f6638;
    }

    .sq.dark .coord-left,
    .sq.dark .coord-bottom {
      color: #f3f4dc;
    }

    .nav-strip {
      display: grid;
      grid-template-columns: repeat(5, 1fr);
      gap: 6px;
      margin-top: 8px;
    }

    .nav-btn {
      padding: 8px 6px;
      font-size: 0.98rem;
      font-weight: 600;
      text-align: center;
      width: 100%;
    }

    .nav-btn.playing {
      background: var(--accent);
      border-color: var(--accent);
      color: #fff;
    }

    .game-controls-bar {
      display: none;
      grid-template-columns: repeat(4, 1fr);
      gap: 6px;
      margin-top: 8px;
    }

    body.game-mode .game-controls-bar {
      display: grid;
    }

    .theory-controls-bar {
      display: none;
      grid-template-columns: repeat(3, 1fr);
      gap: 6px;
      margin-top: 8px;
    }

    body.theory-mode .theory-controls-bar {
      display: grid;
    }

    .game-ctrl-btn {
      padding: 7px 6px;
      font-size: 0.78rem;
      font-weight: 600;
      text-align: center;
      white-space: nowrap;
    }

    .game-banner-strip {
      display: none;
      margin-top: 8px;
      padding: 7px 10px;
      border-radius: 6px;
      background: var(--panel-2);
      border: 1px solid var(--border);
      font-size: 0.8rem;
      color: var(--muted);
      text-align: center;
    }

    body.game-mode .game-banner-strip.has-msg {
      display: block;
    }

    .draw-offer-strip {
      display: none;
      margin-top: 8px;
      padding: 8px 10px;
      border-radius: 6px;
      background: rgba(56, 189, 248, 0.14);
      border: 1px solid #38bdf8;
      font-size: 0.82rem;
      color: #e0f2fe;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      flex-wrap: wrap;
    }

    body.game-mode .draw-offer-strip.visible {
      display: flex;
    }

    .btn-row {
      display: flex;
      flex-wrap: wrap;
      gap: 5px;
      margin-top: 6px;
      align-items: center;
    }

    .form-row {
      display: flex;
      flex-wrap: wrap;
      gap: 5px;
      margin-bottom: 5px;
      align-items: center;
    }

    input[type="text"], input[type="password"], select {
      background: var(--panel-2);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 5px 8px;
      font-size: 0.82rem;
      font-family: inherit;
      flex: 1;
      min-width: 120px;
    }

    button {
      background: var(--panel-2);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 5px 9px;
      font-size: 0.82rem;
      cursor: pointer;
    }

    button:hover:not(:disabled) { background: #2a3442; }
    button:disabled { opacity: 0.48; cursor: not-allowed; }
    button.primary { background: var(--accent); border-color: var(--accent); color: #fff; }
    button.primary:hover:not(:disabled) { background: #2563eb; }
    button.active-toggle { background: rgba(56, 189, 248, 0.2); border-color: #38bdf8; color: #bae6fd; }
    button.danger { background: transparent; border-color: #7f1d1d; color: #fca5a5; }
    button.danger:hover:not(:disabled) { background: #450a0a; }
    button.mini { padding: 2px 6px; font-size: 0.7rem; }

    .tree-wrap {
      background: var(--panel-2);
      border: 1px solid var(--border);
      padding: 7px;
      border-radius: 6px;
      min-height: 56px;
      height: 112px;
      max-height: 360px;
      overflow-y: auto;
      overscroll-behavior: contain;
      resize: vertical;
      scroll-behavior: auto;
      display: flex;
      flex-direction: column;
      gap: 5px;
    }

    .main-pairs {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 5px;
    }

    .move-pair {
      display: inline-flex;
      align-items: center;
      gap: 2px;
      background: rgba(15, 18, 22, 0.45);
      border: 1px solid rgba(148, 163, 184, 0.16);
      border-radius: 5px;
      padding: 1px 4px;
    }

    .move-num {
      font-size: 0.74rem;
      color: var(--muted);
      font-weight: 600;
      margin-right: 2px;
    }

    .branch-frame {
      margin-top: 3px;
      margin-left: 8px;
      padding: 5px 7px;
      border-left: 3px solid var(--branch-border);
      border-top: 1px solid rgba(56, 189, 248, 0.25);
      border-right: 1px solid rgba(56, 189, 248, 0.25);
      border-bottom: 1px solid rgba(56, 189, 248, 0.25);
      border-radius: 0 6px 6px 0;
      background: var(--branch-bg);
      display: flex;
      flex-direction: column;
      gap: 4px;
    }

    .branch-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 6px;
      font-size: 0.72rem;
      color: #7dd3fc;
      font-weight: 600;
    }

    .branch-moves {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 4px;
    }

    .move-item {
      padding: 2px 5px;
      border-radius: 4px;
      font-size: 0.8rem;
      cursor: pointer;
    }

    .move-item:hover { background: #2d3746; }
    .move-item.active {
      background: var(--accent);
      color: #fff;
      font-weight: 600;
      box-shadow: 0 0 0 2px rgba(147, 197, 253, 0.65);
    }
    .move-item.has-note::after { content: " *"; color: #facc15; }

    .pgn-collection-bar {
      display: none;
      flex-direction: column;
      gap: 5px;
      background: rgba(15, 18, 22, 0.45);
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 6px;
      margin-bottom: 6px;
    }

    .pgn-collection-bar.visible {
      display: flex;
    }

    .pgn-collection-nav {
      display: flex;
      align-items: center;
      gap: 5px;
    }

    .pgn-collection-nav select {
      flex: 1;
      min-width: 0;
      padding: 4px 6px;
      font-size: 0.78rem;
    }

    .pgn-clickable-wrap {
      display: flex;
      flex-wrap: wrap;
      gap: 4px;
      background: var(--panel-2);
      padding: 6px;
      border-radius: 6px;
      min-height: 36px;
      max-height: 76px;
      overflow-y: auto;
      overscroll-behavior: contain;
      scroll-behavior: auto;
    }

    .note-box-shell {
      background: var(--panel-2);
      border: 1px solid var(--border);
      border-radius: 6px;
      overflow: hidden;
    }

    .note-move-bar {
      display: flex;
      justify-content: center;
      align-items: center;
      padding: 4px 8px;
      background: rgba(15, 18, 22, 0.45);
      border-bottom: 1px solid var(--border);
    }

    .note-move-chip {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      padding: 2px 10px;
      border-radius: 4px;
      background: rgba(59, 130, 246, 0.18);
      border: 1px solid rgba(96, 165, 250, 0.45);
      color: #93c5fd;
      font-weight: 600;
      font-size: 0.8rem;
      cursor: pointer;
      transition: background 0.15s ease, color 0.15s ease;
    }

    .note-move-chip:hover:not(:disabled) {
      background: var(--accent);
      border-color: var(--accent);
      color: #fff;
    }

    .note-move-chip:disabled {
      opacity: 0.55;
      cursor: default;
    }

    textarea {
      width: 100%;
      min-height: 44px;
      max-height: 360px;
      background: transparent;
      color: var(--text);
      border: none;
      padding: 6px 8px;
      font-family: inherit;
      font-size: 0.82rem;
      line-height: 1.35;
      resize: vertical;
      outline: none;
    }

    textarea[readonly] {
      opacity: 0.9;
      cursor: default;
      background: rgba(24, 30, 38, 0.55);
    }

    .rep-sections {
      display: flex;
      flex-direction: column;
      gap: 5px;
      margin-top: 5px;
    }

    .rep-col {
      background: var(--panel-2);
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 5px 7px;
    }

    .rep-toggle {
      width: 100%;
      display: flex;
      justify-content: space-between;
      align-items: center;
      background: transparent;
      border: none;
      padding: 1px 3px;
      font-size: 0.8rem;
      font-weight: 600;
      color: var(--text);
    }

    .rep-toggle:hover { background: rgba(255, 255, 255, 0.04); }

    .rep-body {
      margin-top: 5px;
      padding-top: 4px;
      border-top: 1px solid var(--border);
      max-height: 80px;
      overflow-y: auto;
    }

    .rep-body.collapsed { display: none; }

    .rep-item {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 6px;
      padding: 3px 6px;
      border-radius: 4px;
      background: rgba(15, 18, 22, 0.45);
      margin-bottom: 4px;
      font-size: 0.8rem;
    }

    .rep-item:last-child { margin-bottom: 0; }
    .rep-name { cursor: pointer; flex: 1; }
    .rep-name:hover { color: #93c5fd; }
    .badge { font-size: 0.72rem; color: var(--muted); }

    .col-modal-backdrop {
      display: none;
      position: fixed;
      inset: 0;
      width: 100vw;
      height: 100vh;
      z-index: 155;
      background: rgba(10, 13, 18, 0.62);
      align-items: center;
      justify-content: center;
      padding: 16px;
    }

    .col-modal-backdrop.open {
      display: flex;
    }

    .col-modal-card {
      position: relative;
      width: 100%;
      max-width: 400px;
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 18px;
      box-shadow: 0 20px 48px rgba(0, 0, 0, 0.82);
    }

    .col-modal-title {
      font-size: 1rem;
      font-weight: 700;
      margin-bottom: 4px;
      padding-right: 28px;
    }

    .col-modal-sub {
      font-size: 0.8rem;
      color: var(--muted);
      margin-bottom: 12px;
      line-height: 1.38;
    }

    .col-side-grid {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 8px;
      margin-top: 6px;
    }

    .col-side-btn {
      padding: 12px 10px;
      font-size: 0.9rem;
      font-weight: 700;
      border-radius: 8px;
    }

    .col-field-block {
      margin-bottom: 10px;
      text-align: left;
    }

    .col-field-label {
      display: block;
      font-size: 0.75rem;
      font-weight: 600;
      color: var(--muted);
      margin-bottom: 4px;
    }

    .col-field-block select,
    .col-field-block input[type="text"] {
      width: 100%;
    }

    .col-divider {
      display: flex;
      align-items: center;
      gap: 8px;
      margin: 10px 0;
      color: var(--muted);
      font-size: 0.72rem;
      text-transform: uppercase;
      letter-spacing: 0.04em;
    }

    .col-divider::before,
    .col-divider::after {
      content: "";
      flex: 1;
      height: 1px;
      background: var(--border);
    }

    .pos-modal-backdrop {
      display: none;
      position: fixed;
      inset: 0;
      width: 100vw;
      height: 100vh;
      z-index: 156;
      background: rgba(10, 13, 18, 0.68);
      align-items: center;
      justify-content: center;
      padding: 14px;
    }

    .pos-modal-backdrop.open {
      display: flex;
    }

    .pos-modal-card {
      position: relative;
      width: 100%;
      max-width: 440px;
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 16px;
      box-shadow: 0 22px 52px rgba(0, 0, 0, 0.85);
    }

    .pos-edit-grid {
      width: 100%;
      max-width: 340px;
      aspect-ratio: 1 / 1;
      margin: 8px auto;
      display: grid;
      grid-template-columns: repeat(8, 1fr);
      grid-template-rows: repeat(8, 1fr);
      border: 2px solid var(--border);
      border-radius: 6px;
      overflow: hidden;
      user-select: none;
    }

    .pos-edit-sq {
      display: flex;
      align-items: center;
      justify-content: center;
      font-size: 1.45rem;
      cursor: pointer;
    }

    .pos-edit-sq.light { background: var(--light); color: #181818; }
    .pos-edit-sq.dark { background: var(--dark); color: #181818; }

    .pos-palette-row {
      display: flex;
      flex-wrap: wrap;
      gap: 4px;
      margin-top: 8px;
      justify-content: center;
    }

    .pos-piece-btn {
      width: 32px;
      height: 32px;
      padding: 0;
      font-size: 1.2rem;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      border-radius: 5px;
    }

    .pos-piece-btn.selected-tool {
      border-color: #38bdf8;
      box-shadow: 0 0 0 2px rgba(56, 189, 248, 0.55);
      background: #253346;
    }

    .theory-left-pane {
      display: none;
    }

    body.theory-mode .workspace {
      display: grid;
      grid-template-columns: minmax(360px, 1fr) auto;
      gap: 14px;
      align-items: start;
      max-width: 1380px;
      margin: 0 auto;
    }

    body.theory-mode .theory-left-pane {
      position: relative;
      display: flex;
      flex-direction: column;
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 12px;
      height: calc(100vh - 24px);
      min-height: 520px;
    }

    body.theory-mode .board-center-stage {
      width: auto;
      justify-content: flex-end;
    }

    body.theory-mode .side-col,
    body.theory-mode .side-board-actions,
    body.theory-mode .eval-wrap {
      display: none !important;
    }

    @media (max-width: 1120px) {
      body.theory-mode .workspace {
        grid-template-columns: 1fr;
      }

      body.theory-mode .theory-left-pane {
        height: auto;
        min-height: 360px;
      }

      body.theory-mode .board-center-stage {
        width: 100%;
        justify-content: center;
      }
    }

    .theory-topic-bar {
      display: flex;
      gap: 6px;
      margin-bottom: 8px;
      flex-wrap: wrap;
      align-items: center;
    }

    .theory-scroll-box {
      flex: 1;
      overflow-y: auto;
      overscroll-behavior: contain;
      background: var(--panel-2);
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 14px 16px;
      font-size: 1.06rem;
      line-height: 1.68;
      color: var(--text);
      user-select: text;
    }

    .theory-scroll-box h3 {
      margin: 0 0 10px 0;
      font-size: 1.18em;
      color: #93c5fd;
    }

    .theory-scroll-box p {
      margin: 0 0 13px 0;
    }

    .theory-scroll-box p:last-child {
      margin-bottom: 0;
    }

    mark.theory-hl {
      color: #111827;
      padding: 0;
      margin: 0;
      border: none;
      border-radius: 0;
      font-weight: inherit;
      font-size: inherit;
      line-height: inherit;
      box-shadow: none;
      cursor: pointer;
    }

    mark.theory-hl.selected-for-clear {
      box-shadow: inset 0 -2px 0 #ef4444;
    }

    span.theory-move-link {
      padding: 0;
      margin: 0;
      border: none;
      background: transparent;
      color: inherit;
      font-weight: inherit;
      font-size: inherit;
      line-height: inherit;
      text-decoration: underline;
      text-decoration-style: dotted;
      text-decoration-color: rgba(147, 197, 253, 0.75);
      text-underline-offset: 2px;
      cursor: pointer;
    }

    span.theory-move-link:hover {
      color: #93c5fd;
      text-decoration-style: solid;
      text-decoration-color: #93c5fd;
    }

    span.theory-sq-link {
      padding: 0;
      margin: 0;
      border: none;
      background: transparent;
      color: inherit;
      font-weight: inherit;
      font-size: inherit;
      line-height: inherit;
      text-decoration: underline;
      text-decoration-style: dotted;
      text-decoration-color: rgba(251, 146, 60, 0.8);
      text-underline-offset: 2px;
      cursor: pointer;
    }

    span.theory-sq-link:hover,
    span.theory-sq-link.sq-active {
      color: #fdba74;
      text-decoration-style: solid;
      text-decoration-color: #fb923c;
    }

    .theory-tools-bar {
      position: relative;
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 6px;
      margin-top: 8px;
    }

    .highlighter-group {
      position: relative;
      display: inline-flex;
      align-items: center;
      gap: 4px;
    }

    .color-dot-btn {
      width: 24px;
      height: 24px;
      padding: 0;
      border-radius: 50%;
      border: 2px solid #cbd5e1;
      background: #facc15;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      flex-shrink: 0;
    }

    .color-dot-btn:hover {
      transform: scale(1.06);
    }

    .color-dropdown {
      display: none;
      position: absolute;
      bottom: calc(100% + 6px);
      left: 0;
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 6px 8px;
      box-shadow: 0 10px 24px rgba(0, 0, 0, 0.55);
      z-index: 30;
      gap: 6px;
      align-items: center;
    }

    .color-dropdown.open {
      display: inline-flex;
    }

    .color-swatch-choice {
      width: 22px;
      height: 22px;
      padding: 0;
      border-radius: 50%;
      border: 2px solid rgba(255, 255, 255, 0.35);
      cursor: pointer;
    }

    .color-swatch-choice.active {
      border-color: #ffffff;
      box-shadow: 0 0 0 2px var(--accent);
    }

    .theory-font-select {
      min-width: 112px;
      flex: 0 0 auto;
      padding: 5px 7px;
      font-size: 0.78rem;
    }

    .theory-popup-toast {
      display: none;
      position: fixed;
      left: 50%;
      bottom: 24px;
      transform: translateX(-50%);
      background: #1e293b;
      color: #fde68a;
      border: 1px solid #f59e0b;
      border-radius: 7px;
      padding: 7px 14px;
      font-size: 0.84rem;
      font-weight: 600;
      box-shadow: 0 10px 24px rgba(0, 0, 0, 0.65);
      z-index: 200;
      white-space: nowrap;
    }

    .theory-popup-toast.show {
      display: block;
    }

    .theory-note-drawer {
      margin-top: 8px;
      background: var(--panel-2);
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 8px;
    }

    .theory-note-drawer textarea {
      min-height: 68px;
      background: rgba(15, 18, 22, 0.45);
      border: 1px solid var(--border);
      border-radius: 5px;
      margin-top: 4px;
    }

    .author-editor-drawer {
      position: fixed;
      top: 32px;
      left: 32px;
      width: min(860px, 94vw);
      height: min(740px, 90vh);
      min-width: 360px;
      min-height: 280px;
      max-width: 98vw;
      max-height: 97vh;
      background: var(--panel);
      border: 1px solid #38bdf8;
      border-radius: 10px;
      padding: 12px 14px 14px;
      box-shadow: 0 22px 54px rgba(0, 0, 0, 0.78);
      z-index: 95;
      display: none;
      flex-direction: column;
      overflow: hidden;
      overscroll-behavior: contain;
    }

    .author-editor-drawer.open {
      display: flex;
    }

    .author-editor-drawer.fullscreen-mode {
      top: 1.5vh !important;
      left: 1.5vw !important;
      width: 97vw !important;
      height: 97vh !important;
      max-width: 97vw !important;
      max-height: 97vh !important;
    }

    .author-edge {
      position: absolute;
      z-index: 12;
      user-select: none;
      touch-action: none;
    }

    .author-edge-n { top: -4px; left: 10px; right: 10px; height: 8px; cursor: ns-resize; }
    .author-edge-s { bottom: -4px; left: 10px; right: 10px; height: 8px; cursor: ns-resize; }
    .author-edge-w { left: -4px; top: 10px; bottom: 10px; width: 8px; cursor: ew-resize; }
    .author-edge-e { right: -4px; top: 10px; bottom: 10px; width: 8px; cursor: ew-resize; }
    .author-edge-nw { top: -5px; left: -5px; width: 14px; height: 14px; cursor: nwse-resize; z-index: 14; }
    .author-edge-ne { top: -5px; right: -5px; width: 14px; height: 14px; cursor: nesw-resize; z-index: 14; }
    .author-edge-sw { bottom: -5px; left: -5px; width: 14px; height: 14px; cursor: nesw-resize; z-index: 14; }
    .author-edge-se {
      bottom: -5px; right: -5px; width: 18px; height: 18px; cursor: nwse-resize; z-index: 14;
      display: flex; align-items: flex-end; justify-content: flex-end; padding: 2px 3px;
      color: #7dd3fc; font-size: 0.76rem; line-height: 1;
    }

    .author-editor-drawer.fullscreen-mode .author-edge {
      display: none;
    }

    .author-drag-header {
      position: relative;
      z-index: 5;
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 8px;
      padding-bottom: 6px;
      margin-bottom: 6px;
      border-bottom: 1px solid var(--border);
      cursor: move;
      user-select: none;
      flex-shrink: 0;
    }

    .author-meta-strip {
      position: relative;
      z-index: 5;
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 6px;
      margin-bottom: 6px;
      flex-shrink: 0;
    }

    .author-meta-pill {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      max-width: 240px;
      padding: 3px 9px;
      border-radius: 999px;
      background: var(--panel-2);
      border: 1px solid var(--border);
      color: var(--text);
      font-size: 0.74rem;
      cursor: pointer;
      transition: border-color 0.15s ease, background 0.15s ease;
    }

    .author-meta-pill:hover {
      border-color: #38bdf8;
      background: #26303d;
    }

    .author-meta-pill.active-pill {
      border-color: #38bdf8;
      background: rgba(56, 189, 248, 0.16);
    }

    .author-pill-k { color: var(--muted); font-weight: 600; flex-shrink: 0; }
    .author-pill-v { color: #e2e8f0; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

    .author-meta-inline-editor {
      display: none;
      align-items: center;
      gap: 6px;
      width: 100%;
      padding: 5px 8px;
      background: rgba(15, 18, 22, 0.65);
      border: 1px solid #38bdf8;
      border-radius: 6px;
      margin-top: 2px;
    }

    .author-meta-inline-editor.open { display: flex; }
    .author-meta-inline-label { font-size: 0.74rem; color: #7dd3fc; font-weight: 700; white-space: nowrap; }
    .author-meta-inline-editor input[type="text"] { flex: 1; padding: 4px 8px; font-size: 0.82rem; background: var(--panel-2); }

    .author-editor-body { position: relative; z-index: 5; flex: 1; min-height: 0; display: flex; flex-direction: column; }
    .author-paragraphs-wrap { flex: 1; min-height: 0; display: flex; flex-direction: column; }
    .author-paragraphs-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 4px; flex-shrink: 0; }
    .author-field-label { font-size: 0.75rem; color: var(--muted); font-weight: 600; }

    .author-editor-drawer textarea {
      flex: 1; width: 100%; height: 100%; min-height: 200px; max-height: none;
      background: var(--panel-2); border: 1px solid var(--border); border-radius: 6px;
      padding: 12px 14px; font-size: 1rem; line-height: 1.62; resize: none; overscroll-behavior: contain;
    }

    .author-footer-bar { display: flex; justify-content: space-between; align-items: center; margin-top: 8px; flex-shrink: 0; }

    body.landing-mode .side-col,
    body.landing-mode .nav-strip,
    body.landing-mode .game-controls-bar,
    body.landing-mode .theory-controls-bar,
    body.landing-mode .game-banner-strip,
    body.landing-mode .draw-offer-strip,
    body.landing-mode .side-board-actions,
    body.landing-mode .eval-wrap,
    body.landing-mode .theory-left-pane,
    body.landing-mode .rook-widget {
      display: none !important;
    }

    body.game-mode .side-col,
    body.game-mode .side-board-actions,
    body.game-mode .eval-wrap,
    body.game-mode .rook-widget.analysis-rook {
      display: none !important;
    }

    .landing-backdrop {
      display: none;
      position: fixed;
      inset: 0;
      width: 100vw;
      height: 100vh;
      z-index: 120;
      background: rgba(10, 13, 18, 0.34);
      align-items: center;
      justify-content: center;
      padding: 16px;
    }

    body:not(.auth-required).landing-mode .landing-backdrop,
    body:not(.auth-required).menu-open .landing-backdrop {
      display: flex;
    }

    body.menu-locked {
      overflow: hidden;
    }

    .landing-card {
      position: relative;
      width: 100%;
      max-width: 360px;
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 18px;
      box-shadow: 0 18px 44px rgba(0, 0, 0, 0.78);
    }


    @media (max-width: 720px) {
      body.landing-mode .board-card { display: none !important; }
      body:not(.auth-required).landing-mode .landing-backdrop {
        background: var(--bg);
        align-items: flex-start;
        padding: 14vh 18px 24px;
        overflow-y: auto;
      }
      body.landing-mode .landing-card {
        max-width: 440px;
        margin: 0 auto;
        padding: 22px 20px;
        box-shadow: none;
      }
      body.landing-mode .landing-greeting { font-size: 1.15rem; }
      body.landing-mode .landing-stack { gap: 12px; }
      body.landing-mode .landing-main-btn { padding: 16px 16px; font-size: 1.02rem; border-radius: 12px; }
    }

    .menu-close-x {
      display: none;
      position: absolute;
      top: 10px;
      right: 10px;
      width: 26px;
      height: 26px;
      padding: 0;
      border-radius: 6px;
      font-size: 0.9rem;
      font-weight: 700;
      line-height: 1;
      align-items: center;
      justify-content: center;
      z-index: 5;
    }

    body.menu-open .menu-close-x {
      display: inline-flex;
    }

    .landing-greeting-wrap {
      margin-bottom: 12px;
      padding-bottom: 10px;
      padding-right: 28px;
      border-bottom: 1px solid var(--border);
    }

    body.menu-open .landing-greeting-wrap { display: none; }
    body.menu-open #landStepMain .landing-stack { padding-top: 22px; }

    .landing-greeting {
      font-size: 1rem;
      font-weight: 700;
      color: var(--text);
      line-height: 1.35;
    }

    .landing-top {
      display: flex;
      justify-content: space-between;
      align-items: center;
      margin-bottom: 10px;
      gap: 8px;
    }

    body.menu-open .landing-top { padding-right: 32px; }

    .landing-title {
      font-size: 0.92rem;
      font-weight: 700;
      color: var(--muted);
    }

    .landing-stack { display: flex; flex-direction: column; gap: 8px; }
    .landing-sub-row { display: flex; gap: 8px; }
    .landing-sub-row button { flex: 1; padding: 9px 10px; font-weight: 600; }

    .landing-main-btn {
      width: 100%;
      padding: 10px 12px;
      font-size: 0.9rem;
      font-weight: 600;
      text-align: left;
      display: flex;
      justify-content: space-between;
      align-items: center;
    }

    .landing-hint { font-size: 0.78rem; color: var(--muted); line-height: 1.35; margin-bottom: 8px; }

    .landing-setting-row {
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding: 7px 0;
      border-bottom: 1px solid var(--border);
      font-size: 0.82rem;
      gap: 8px;
    }

    .landing-setting-row:last-of-type { border-bottom: none; }

    .board-modal-backdrop {
      display: none;
      position: fixed;
      inset: 0;
      width: 100vw;
      height: 100vh;
      z-index: 140;
      background: rgba(10, 13, 18, 0.36);
      align-items: center;
      justify-content: center;
      padding: 16px;
    }

    .board-modal-backdrop.open { display: flex; }

    .board-modal-card {
      position: relative;
      width: 100%;
      max-width: 360px;
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 18px;
      box-shadow: 0 18px 44px rgba(0, 0, 0, 0.78);
      text-align: center;
    }

    .modal-close-x {
      position: absolute;
      top: 10px;
      right: 10px;
      width: 26px;
      height: 26px;
      padding: 0;
      border-radius: 6px;
      font-size: 0.9rem;
      font-weight: 700;
      line-height: 1;
      display: inline-flex;
      align-items: center;
      justify-content: center;
    }

    .promo-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; margin-top: 10px; }
    .promo-btn { display: flex; flex-direction: column; align-items: center; gap: 4px; padding: 10px 6px; font-weight: 600; }
    .promo-glyph { font-size: 1.6rem; line-height: 1; }
    .game-over-title { font-size: 1.15rem; font-weight: 700; margin-bottom: 6px; padding-right: 24px; }
    .game-over-sub { font-size: 0.82rem; color: var(--muted); margin-bottom: 12px; line-height: 1.4; }
    .game-over-status { font-size: 0.82rem; color: #93c5fd; margin-bottom: 12px; min-height: 18px; line-height: 1.35; }
  </style>
</head>
<body>
  <!-- Login / Create Account Gate (Shown First Before Entering Account & Main Menu) -->
  <div class="auth-gate-backdrop" id="authGateBackdrop" aria-modal="true" role="dialog">
    <div class="auth-card" onclick="event.stopPropagation()">
      <div class="auth-brand">Chess Studio</div>
      <div class="auth-sub" id="authSubtitle">Log in to your account or create a new one to play games, analyze positions, and train.</div>

      <div class="auth-tabs">
        <button type="button" class="auth-tab-btn active" id="authTabLoginBtn">Log In</button>
        <button type="button" class="auth-tab-btn" id="authTabRegisterBtn">Create Account</button>
      </div>

      <form id="authForm">
        <div class="auth-field">
          <label for="authUsernameInput">Account / Username</label>
          <input type="text" id="authUsernameInput" autocomplete="username" placeholder="e.g. player1" required />
        </div>
        <div class="auth-field">
          <label for="authPasswordInput">Password</label>
          <input type="password" id="authPasswordInput" autocomplete="current-password" placeholder="Enter password" required />
        </div>
        <div class="auth-error" id="authErrorMsg"></div>
        <button type="submit" class="primary auth-submit-btn" id="authSubmitBtn">Log In</button>
      </form>
    </div>
  </div>

  <div class="workspace">
    <!-- Analysis View Rook -->
    <div class="rook-widget analysis-rook" id="rookWidget" title="Drag rook to move · Click sections">
      <svg class="rook-svg" viewBox="0 0 280 540" preserveAspectRatio="none" role="img" aria-label="Interactive Chess Rook Menu">
        <g data-rook-section="battlements">
          <path class="rook-part" d="M 30 10 H 72 V 38 H 119 V 10 H 161 V 38 H 208 V 10 H 250 V 86 H 30 Z" />
          <text class="rook-label" x="140" y="64">Coming soon</text>
        </g>
        <g data-rook-section="upper-cone">
          <polygon class="rook-part" id="analysisUpperConePart" points="35,86 245,86 202,144 78,144" />
          <text class="rook-label" id="analysisUpperConeLabel" x="140" y="115">Voice: Off</text>
        </g>
        <g data-rook-section="shaft">
          <rect class="rook-part" x="78" y="144" width="124" height="222" rx="3" />
          <text class="rook-label" x="140" y="255">Best Move</text>
        </g>
        <g data-rook-section="lower-cone">
          <polygon class="rook-part" points="78,366 202,366 248,422 32,422" />
          <text class="rook-label" x="140" y="394">Coming soon</text>
        </g>
        <g data-rook-section="upper-plinth">
          <rect class="rook-part" id="analysisUpperPlinthPart" x="20" y="422" width="240" height="46" rx="4" />
          <text class="rook-label" id="analysisUpperPlinthLabel" x="140" y="445">Manual Response</text>
        </g>
        <g data-rook-section="base-plinth">
          <rect class="rook-part" x="8" y="468" width="264" height="60" rx="6" />
          <text class="rook-label" x="140" y="498">Coming soon</text>
        </g>
      </svg>
    </div>

    <!-- Game Mode Left Rook -->
    <div class="rook-widget game-side-rook left-rook castle-locked" id="gameLeftRook" data-castle-side="left" title="Click sections or drag onto board to castle left">
      <svg class="rook-svg" viewBox="0 0 280 540" preserveAspectRatio="none" role="img" aria-label="Left Interactive Castling Rook">
        <g data-rook-section="battlements">
          <path class="rook-part" d="M 30 10 H 72 V 38 H 119 V 10 H 161 V 38 H 208 V 10 H 250 V 86 H 30 Z" />
          <text class="rook-label" x="140" y="64">Coming soon</text>
        </g>
        <g data-rook-section="upper-cone">
          <polygon class="rook-part" points="35,86 245,86 202,144 78,144" />
          <text class="rook-label" x="140" y="115">Coming soon</text>
        </g>
        <g data-rook-section="shaft">
          <rect class="rook-part" x="78" y="144" width="124" height="222" rx="3" />
          <text class="rook-label" x="140" y="255">Coming soon</text>
        </g>
        <g data-rook-section="lower-cone">
          <polygon class="rook-part" points="78,366 202,366 248,422 32,422" />
          <text class="rook-label" x="140" y="394">Coming soon</text>
        </g>
        <g data-rook-section="upper-plinth">
          <rect class="rook-part" x="20" y="422" width="240" height="46" rx="4" />
          <text class="rook-label" x="140" y="445">Coming soon</text>
        </g>
        <g data-rook-section="base-plinth">
          <rect class="rook-part" x="8" y="468" width="264" height="60" rx="6" />
          <text class="rook-label" x="140" y="498">Coming soon</text>
        </g>
      </svg>
    </div>

    <!-- Game Mode Right Rook -->
    <div class="rook-widget game-side-rook right-rook castle-locked" id="gameRightRook" data-castle-side="right" title="Click sections or drag onto board to castle right">
      <svg class="rook-svg" viewBox="0 0 280 540" preserveAspectRatio="none" role="img" aria-label="Right Interactive Castling Rook">
        <g data-rook-section="battlements">
          <path class="rook-part" d="M 30 10 H 72 V 38 H 119 V 10 H 161 V 38 H 208 V 10 H 250 V 86 H 30 Z" />
          <text class="rook-label" x="140" y="64">Coming soon</text>
        </g>
        <g data-rook-section="upper-cone">
          <polygon class="rook-part" points="35,86 245,86 202,144 78,144" />
          <text class="rook-label" x="140" y="115">Coming soon</text>
        </g>
        <g data-rook-section="shaft">
          <rect class="rook-part" x="78" y="144" width="124" height="222" rx="3" />
          <text class="rook-label" x="140" y="255">Coming soon</text>
        </g>
        <g data-rook-section="lower-cone">
          <polygon class="rook-part" points="78,366 202,366 248,422 32,422" />
          <text class="rook-label" x="140" y="394">Coming soon</text>
        </g>
        <g data-rook-section="upper-plinth">
          <rect class="rook-part" x="20" y="422" width="240" height="46" rx="4" />
          <text class="rook-label" x="140" y="445">Coming soon</text>
        </g>
        <g data-rook-section="base-plinth">
          <rect class="rook-part" x="8" y="468" width="264" height="60" rx="6" />
          <text class="rook-label" x="140" y="498">Coming soon</text>
        </g>
      </svg>
    </div>

    <div class="theory-left-pane" id="theoryLeftPane">
      <div class="header-bar">
        <strong>Learn Theory</strong>
        <div style="display:flex;align-items:center;gap:6px;">
          <span class="badge" id="theoryAccountBadge">Account: username</span>
          <button type="button" class="mini" id="theoryAuthorToggleBtn">Author Mode</button>
        </div>
      </div>

      <div class="theory-topic-bar">
        <select id="theoryCategorySelect" title="Theory Topic"></select>
        <select id="theoryLessonSelect" title="Lesson"></select>
        <button type="button" id="theoryMenuBtn" class="primary">Menu</button>
      </div>

      <div class="theory-scroll-box" id="theoryTextContainer"></div>

      <div class="theory-popup-toast" id="theoryPopupToast">Highlight not specified</div>

      <div class="theory-tools-bar" id="theoryToolsBar">
        <button type="button" id="theoryLoadMovesBtn" class="primary">Load Moves</button>
        <div class="highlighter-group">
          <button type="button" id="theoryHighlightBtn" class="primary">Highlighter</button>
          <button type="button" class="color-dot-btn" id="theoryColorDotBtn" title="Choose highlighter color"></button>
          <div class="color-dropdown" id="theoryColorDropdown" role="menu">
            <button type="button" class="color-swatch-choice active" data-color="#facc15" title="Yellow" style="background:#facc15;"></button>
            <button type="button" class="color-swatch-choice" data-color="#4ade80" title="Green" style="background:#4ade80;"></button>
            <button type="button" class="color-swatch-choice" data-color="#38bdf8" title="Cyan" style="background:#38bdf8;"></button>
            <button type="button" class="color-swatch-choice" data-color="#fb7185" title="Coral" style="background:#fb7185;"></button>
            <button type="button" class="color-swatch-choice" data-color="#c084fc" title="Violet" style="background:#c084fc;"></button>
            <button type="button" class="color-swatch-choice" data-color="#fdba74" title="Peach" style="background:#fdba74;"></button>
          </div>
        </div>
        <button type="button" id="theoryClearHlBtn">Clear Highlights</button>
        <button type="button" id="theoryTakeNoteBtn">Take Note</button>
        <select id="theoryFontSizeSelect" class="theory-font-select" title="Font Size">
          <option value="0.96rem">Font: Small</option>
          <option value="1.06rem" selected>Font: Medium</option>
          <option value="1.2rem">Font: Large</option>
          <option value="1.36rem">Font: XL</option>
        </select>
        <span class="badge" id="theorySaveStatus" style="margin-left:auto;"></span>
      </div>

      <div class="theory-note-drawer" id="theoryNoteDrawer" style="display:none;">
        <div class="header-bar" style="margin-bottom:2px;">
          <span class="badge" style="color:var(--text);font-weight:600;">Saved Account Note</span>
          <button type="button" class="mini" id="theoryCloseNoteBtn">Close</button>
        </div>
        <textarea id="theoryNoteInput" placeholder="Write your personal study note for this theory section..."></textarea>
        <div class="btn-row">
          <button type="button" id="theorySaveNoteBtn" class="primary">Save Note</button>
        </div>
      </div>
    </div>

    <div class="author-editor-drawer" id="authorEditorDrawer" aria-label="Author Curriculum Editor">
      <div class="author-edge author-edge-n" data-resize="n" title="Drag top edge to resize"></div>
      <div class="author-edge author-edge-s" data-resize="s" title="Drag bottom edge to resize"></div>
      <div class="author-edge author-edge-w" data-resize="w" title="Drag left edge to resize"></div>
      <div class="author-edge author-edge-e" data-resize="e" title="Drag right edge to resize"></div>
      <div class="author-edge author-edge-nw" data-resize="nw" title="Drag top-left corner to resize"></div>
      <div class="author-edge author-edge-ne" data-resize="ne" title="Drag top-right corner to resize"></div>
      <div class="author-edge author-edge-sw" data-resize="sw" title="Drag bottom-left corner to resize"></div>
      <div class="author-edge author-edge-se" data-resize="se" title="Drag bottom-right corner to resize">&#9698;</div>

      <div class="author-drag-header" id="authorDragHeader">
        <span class="badge" style="color:#7dd3fc;font-weight:700;font-size:0.8rem;">Author Curriculum Editor</span>
        <div style="display:flex;gap:4px;flex-wrap:wrap;">
          <button type="button" class="mini primary" id="authorNewLessonBtn">+ New Lesson</button>
          <button type="button" class="mini" id="authorNewTopicBtn">+ New Topic</button>
          <button type="button" class="mini" id="authorExpandBtn">Expand</button>
          <button type="button" class="mini" id="authorExitBtn">Exit Author</button>
        </div>
      </div>

      <div class="author-meta-strip" id="authorMetaStrip">
        <button type="button" class="author-meta-pill" data-meta-field="topic" id="authorPillTopic" title="Click to edit Topic Title">
          <span class="author-pill-k">Topic:</span>
          <span class="author-pill-v" id="authorPillTopicVal">Pawn Structures</span>
        </button>
        <button type="button" class="author-meta-pill" data-meta-field="lesson" id="authorPillLesson" title="Click to edit Lesson Title">
          <span class="author-pill-k">Lesson:</span>
          <span class="author-pill-v" id="authorPillLessonVal">Isolated Queen's Pawn (IQP)</span>
        </button>
        <button type="button" class="author-meta-pill" data-meta-field="moves" id="authorPillMoves" title="Click to edit Stored Moves">
          <span class="author-pill-k">Moves:</span>
          <span class="author-pill-v" id="authorPillMovesVal">1. d4 d5...</span>
        </button>

        <div class="author-meta-inline-editor" id="authorInlineTopicBox">
          <span class="author-meta-inline-label">Topic Title:</span>
          <input type="text" id="authorTopicTitleInput" placeholder="e.g. Pawn Structures" />
          <button type="button" class="mini primary" data-close-meta="true">Done</button>
        </div>

        <div class="author-meta-inline-editor" id="authorInlineLessonBox">
          <span class="author-meta-inline-label">Lesson Title:</span>
          <input type="text" id="authorLessonTitleInput" placeholder="e.g. Isolated Queen's Pawn (IQP)" />
          <button type="button" class="mini primary" data-close-meta="true">Done</button>
        </div>

        <div class="author-meta-inline-editor" id="authorInlineMovesBox">
          <span class="author-meta-inline-label">Stored Moves (PGN):</span>
          <input type="text" id="authorStoredMovesInput" placeholder="e.g. 1. d4 d5 2. c4 e6 ..." />
          <button type="button" class="mini primary" data-close-meta="true">Done</button>
        </div>
      </div>

      <div class="author-editor-body">
        <div class="author-paragraphs-wrap">
          <div class="author-paragraphs-head">
            <label class="author-field-label" for="authorParagraphsInput">Lesson Paragraphs (click Topic, Lesson, or Moves above to edit them)</label>
          </div>
          <textarea id="authorParagraphsInput" placeholder="Write your lesson paragraphs here (leave a blank line between paragraphs)..."></textarea>
        </div>

        <div class="author-footer-bar">
          <button type="button" class="danger mini" id="authorDeleteLessonBtn">Delete Lesson</button>
          <button type="button" class="primary" id="authorSaveCurriculumBtn">Save Shared Curriculum</button>
        </div>
      </div>
    </div>

    <div class="board-center-stage">
      <div class="board-anchor">
        <div class="card board-card">
          <div class="board-shell">
            <div class="side-board-actions">
              <button type="button" id="openLandingBtn" class="side-action-btn">Menu</button>
              <button type="button" id="resetBtn" class="side-action-btn">Reset</button>
              <button type="button" id="flipBtn" class="side-action-btn two-line">
                <span>Flip</span>
                <span>Board</span>
              </button>
            </div>

            <div class="eval-wrap">
              <span class="eval-label" id="evalLabel">0.0</span>
              <div class="eval-bar">
                <div class="eval-white" id="evalWhite" style="height: 50%;"></div>
              </div>
            </div>

            <div class="board" id="board"></div>

            <div class="board-modal-backdrop" id="promotionModal">
              <div class="board-modal-card" onclick="event.stopPropagation()">
                <div class="landing-top" style="margin-bottom:6px;">
                  <span class="landing-title" style="color:var(--text);">Promote Pawn</span>
                  <button type="button" class="mini" id="cancelPromoBtn">Cancel</button>
                </div>
                <div class="landing-hint">Choose which piece to promote your pawn to:</div>
                <div class="promo-grid">
                  <button type="button" class="promo-btn primary" data-promo="q">
                    <span class="promo-glyph" id="promoGlyphQ">&#9813;</span>
                    <span>Queen</span>
                  </button>
                  <button type="button" class="promo-btn" data-promo="r">
                    <span class="promo-glyph" id="promoGlyphR">&#9814;</span>
                    <span>Rook</span>
                  </button>
                  <button type="button" class="promo-btn" data-promo="b">
                    <span class="promo-glyph" id="promoGlyphB">&#9815;</span>
                    <span>Bishop</span>
                  </button>
                  <button type="button" class="promo-btn" data-promo="n">
                    <span class="promo-glyph" id="promoGlyphN">&#9816;</span>
                    <span>Knight</span>
                  </button>
                </div>
              </div>
            </div>

            <div class="board-modal-backdrop" id="confirmModal">
              <div class="board-modal-card" onclick="event.stopPropagation()">
                <div class="game-over-title" id="confirmModalTitle">Confirm</div>
                <div class="game-over-sub" id="confirmModalMessage"></div>
                <div class="landing-sub-row">
                  <button type="button" class="primary" id="confirmPrimaryBtn">Yes</button>
                  <button type="button" id="confirmSecondaryBtn">No</button>
                </div>
              </div>
            </div>

            <div class="board-modal-backdrop" id="authorPinModal">
              <div class="board-modal-card" onclick="event.stopPropagation()">
                <div class="game-over-title">Author Mode</div>
                <div class="game-over-sub">Enter your Author PIN to edit or add shared training materials for students.</div>
                <input type="password" id="authorPinInput" placeholder="Enter Author PIN" style="width:100%;margin-bottom:10px;" />
                <div class="landing-sub-row">
                  <button type="button" class="primary" id="authorPinSubmitBtn">Unlock</button>
                  <button type="button" id="authorPinCancelBtn">Cancel</button>
                </div>
              </div>
            </div>

            <div class="board-modal-backdrop" id="gameOverModal">
              <div class="board-modal-card" onclick="event.stopPropagation()">
                <button type="button" class="modal-close-x" id="closeGameOverXBtn" title="Close results">&times;</button>
                <div class="game-over-title" id="gameOverTitle">Game Over</div>
                <div class="game-over-sub" id="gameOverReason"></div>
                <div class="game-over-status" id="rematchStatusText"></div>
                <div class="landing-sub-row">
                  <button type="button" class="primary" id="rematchBtn">Rematch</button>
                  <button type="button" id="newGameBtn">New Game</button>
                </div>
                <div class="btn-row" style="margin-top:8px;">
                  <button type="button" style="width:100%;" id="gameOverMainMenuBtn">Main Menu</button>
                </div>
              </div>
            </div>

            <div class="landing-backdrop" id="landingBackdrop" aria-modal="true" role="dialog">
              <div class="landing-card" onclick="event.stopPropagation()">
                <button type="button" class="menu-close-x" id="closeMenuXBtn" title="Close menu">&times;</button>

                <div id="landStepMain">
                  <div class="landing-greeting-wrap">
                    <div class="landing-greeting" id="landingGreetingText">Welcome, username — what would you like to do?</div>
                  </div>
                  <div class="landing-stack">
                    <button type="button" class="landing-main-btn primary" id="landPlayGameBtn">
                      <span>Play Game</span>
                      <span class="badge" style="color:#dbeafe;">&#9656;</span>
                    </button>
                    <button type="button" class="landing-main-btn" id="landAnalysisBtn">
                      <span>Analysis</span>
                      <span class="badge">Open Workspace</span>
                    </button>
                    <button type="button" class="landing-main-btn" id="landTrainBtn">
                      <span>Train</span>
                      <span class="badge">&#9656;</span>
                    </button>
                    <button type="button" class="landing-main-btn" id="landSettingsBtn">
                      <span>Settings</span>
                      <span class="badge">&#9656;</span>
                    </button>
                    <button type="button" class="landing-main-btn danger" id="landLogoutBtn">
                      <span>Log Out</span>
                      <span class="badge" style="color:#fca5a5;">Account</span>
                    </button>
                  </div>
                </div>

                <div id="landStepSide" style="display:none;">
                  <div class="landing-top">
                    <span class="landing-title">Play As</span>
                    <button type="button" class="mini" data-back="main">Back</button>
                  </div>
                  <div class="landing-hint">Choose whether you want to play as White or Black:</div>
                  <div class="landing-sub-row">
                    <button type="button" class="primary" id="landSideWhiteBtn">White</button>
                    <button type="button" class="primary" id="landSideBlackBtn">Black</button>
                  </div>
                </div>

                <div id="landStepOpponent" style="display:none;">
                  <div class="landing-top">
                    <span class="landing-title" id="landOpponentTitle">Play With</span>
                    <button type="button" class="mini" data-back="side">Back</button>
                  </div>
                  <div class="landing-hint">Choose who you want to play with:</div>
                  <div class="landing-sub-row">
                    <button type="button" id="landOppHumanBtn">Human</button>
                    <button type="button" class="primary" id="landOppSfBtn">Bot</button>
                  </div>
                </div>

                <div id="landStepTrain" style="display:none;">
                  <div class="landing-top">
                    <span class="landing-title">Train</span>
                    <button type="button" class="mini" data-back="main">Back</button>
                  </div>
                  <div class="landing-stack">
                    <button type="button" class="landing-main-btn" id="landTrainRepBtn">
                      <span>Practice Repertoire</span>
                      <span class="badge">Voice + Auto Reply</span>
                    </button>
                    <button type="button" class="landing-main-btn primary" id="landTrainTheoryBtn">
                      <span>Learn Theory</span>
                      <span class="badge" style="color:#dbeafe;">&#9656;</span>
                    </button>
                  </div>
                </div>

                <div id="landStepSettings" style="display:none;">
                  <div class="landing-top">
                    <span class="landing-title">Settings</span>
                    <button type="button" id="landSettingsBackBtn" class="mini">Back</button>
                  </div>
                  <div class="landing-setting-row">
                    <span>Account Name</span>
                    <span class="badge" id="landAccountNameDisplay">username</span>
                  </div>
                  <div class="landing-setting-row">
                    <span>Show Side Panels</span>
                    <input type="checkbox" id="landPanelsToggle" checked />
                  </div>
                  <div class="landing-setting-row">
                    <span>Show Evaluation Bar</span>
                    <input type="checkbox" id="landEvalToggle" checked />
                  </div>
                  <div class="landing-setting-row">
                    <span>Auto-flip for Black</span>
                    <input type="checkbox" id="landAutoFlipBlack" checked />
                  </div>
                  <div class="landing-setting-row">
                    <span>Show Legal Moves</span>
                    <input type="checkbox" id="landHintsToggle" />
                  </div>
                  <div class="landing-setting-row">
                    <span>Sound</span>
                    <input type="checkbox" id="landSoundToggle" />
                  </div>
                  <div class="btn-row" style="margin-top:10px;">
                    <button type="button" class="primary" style="width:100%;" id="landSettingsDoneBtn">Done</button>
                  </div>
                </div>
              </div>
            </div>
          </div>

          <div class="nav-strip">
            <button type="button" id="startBtn" class="nav-btn" title="Start">|&lt;</button>
            <button type="button" id="backBtn" class="nav-btn" title="Previous move">&lt;</button>
            <button type="button" id="playPauseBtn" class="nav-btn" title="Play / Pause">&#9654;</button>
            <button type="button" id="forwardBtn" class="nav-btn" title="Next move">&gt;</button>
            <button type="button" id="endBtn" class="nav-btn" title="End">&gt;|</button>
          </div>

          <div class="game-controls-bar">
            <button type="button" id="drawGameBtn" class="game-ctrl-btn">Draw</button>
            <button type="button" id="newGameBarBtn" class="game-ctrl-btn">New Game</button>
            <button type="button" id="exitGameBtn" class="game-ctrl-btn danger">Resign</button>
            <button type="button" id="gameMainMenuBtn" class="game-ctrl-btn primary">Menu</button>
          </div>

          <div class="theory-controls-bar">
            <button type="button" id="theoryResetBoardBtn" class="game-ctrl-btn">Reset Board</button>
            <button type="button" id="theoryFlipBtn" class="game-ctrl-btn">Flip Board</button>
            <button type="button" id="theorySfMoveBtn" class="game-ctrl-btn primary">Best Move</button>
          </div>

          <div class="draw-offer-strip" id="drawOfferStrip">
            <span id="drawOfferText">Opponent offered a draw.</span>
            <div style="display:flex;gap:6px;">
              <button type="button" class="mini primary" id="acceptDrawBtn">Accept Draw</button>
              <button type="button" class="mini" id="declineDrawBtn">Decline</button>
            </div>
          </div>

          <div class="game-banner-strip" id="gameBannerStrip"></div>
        </div>
      </div>
    </div>

    <div class="side-col">
      <div class="card" id="moveTreeCard">
        <div class="header-bar">
          <strong>Move Tree &amp; Branches</strong>
          <span id="counterLabel" class="badge"></span>
        </div>
        <div class="tree-wrap" id="movesWrap"></div>
        <div class="btn-row">
          <button type="button" class="mini danger" id="deleteMoveBtn" title="Delete highlighted move and any moves/branches after it">Delete Move</button>
          <button type="button" class="mini" id="editPositionBtn" title="Edit pieces and turn on the board">Edit Position</button>
        </div>
      </div>

      <div class="card">
        <div class="header-bar">
          <strong>Move Note</strong>
          <span id="noteStatus" class="badge"></span>
        </div>
        <div class="note-box-shell">
          <div class="note-move-bar">
            <button type="button" class="note-move-chip" id="noteMoveChip" title="Click to jump to this move">No move</button>
          </div>
          <textarea id="noteInput" readonly placeholder="Click Add Note or Edit Note to write a note for this move..."></textarea>
        </div>
        <div class="btn-row">
          <button type="button" id="noteActionBtn" class="primary">Add Note</button>
          <button type="button" id="cancelNoteBtn" style="display: none;">Cancel</button>
          <button type="button" id="clearNoteBtn" style="display: none;">Clear Note</button>
        </div>
      </div>

      <div class="card">
        <div class="header-bar">
          <strong>Collections</strong>
          <span id="activeRepLabel" class="badge">Nothing selected</span>
        </div>
        <input type="hidden" id="repNameInput" value="" />
        <div class="form-row">
          <button type="button" id="addToCollectionBtn" class="primary" style="flex:1;">Save Game / Line</button>
          <button type="button" id="createCollectionBtn" class="primary" style="flex:1;">Create Collection</button>
        </div>
        <div class="btn-row">
          <button type="button" class="mini" id="freeEditToggleBtn" title="Allow off-line moves/branches or enforce strict repertoire moves">Mode: Strict Line</button>
          <button type="button" class="mini primary" id="saveGameChangesBtn" style="display:none;" title="Save edits back to the currently open collection game">Save to Game</button>
        </div>
        <div class="rep-sections">
          <div class="rep-col">
            <button type="button" class="rep-toggle" id="toggleGeneralRep">
              <span id="generalRepTitle">&#9656; General Collections</span>
              <span id="generalRepCount" class="badge">0</span>
            </button>
            <div class="rep-body collapsed" id="generalRepList"></div>
          </div>
          <div class="rep-col">
            <button type="button" class="rep-toggle" id="toggleWhiteRep">
              <span id="whiteRepTitle">&#9656; White Collections</span>
              <span id="whiteRepCount" class="badge">0</span>
            </button>
            <div class="rep-body collapsed" id="whiteRepList"></div>
          </div>
          <div class="rep-col">
            <button type="button" class="rep-toggle" id="toggleBlackRep">
              <span id="blackRepTitle">&#9656; Black Collections</span>
              <span id="blackRepCount" class="badge">0</span>
            </button>
            <div class="rep-body collapsed" id="blackRepList"></div>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="header-bar">
          <strong>PGN</strong>
          <span id="pgnStatus" class="badge"></span>
        </div>
        <div class="pgn-collection-bar" id="pgnCollectionBar">
          <div class="header-bar" style="margin-bottom:0;">
            <span class="badge" style="color:#7dd3fc;font-weight:600;" id="pgnCollectionHeading">Collection Games</span>
            <span id="pgnCollectionCounter" class="badge"></span>
          </div>
          <div class="pgn-collection-nav">
            <button type="button" class="mini" id="prevPgnGameBtn" title="Previous game in collection">&lt; Prev</button>
            <select id="pgnGameSelect" title="Select game from collection"></select>
            <button type="button" class="mini" id="nextPgnGameBtn" title="Next game in collection">Next &gt;</button>
          </div>
          <div class="btn-row" style="margin-top:6px;">
            <button type="button" class="mini primary" id="saveEntireCollectionBtn" style="width:100%;" title="Save all imported games in this PGN into a permanent White or Black collection">Save Entire Collection</button>
            <button type="button" class="mini primary" id="saveImportedGameBtn" style="width:100%;display:none;" title="Save this imported game">Save Game</button>
          </div>
        </div>
        <div class="pgn-clickable-wrap" id="pgnClickableMoves"></div>
        <input type="file" id="pgnFileInput" accept=".pgn,.txt,text/plain" style="display: none;" />
        <div class="btn-row">
          <button type="button" id="importPgnBtn" class="primary">Import PGN</button>
          <button type="button" id="exportPgnBtn">Export PGN</button>
        </div>
      </div>
    </div>
  </div>

  <!-- Position Editor Modal -->
  <div class="pos-modal-backdrop" id="positionEditorModal" onclick="closePositionEditor()">
    <div class="pos-modal-card" onclick="event.stopPropagation()">
      <button type="button" class="modal-close-x" id="closePosEditorXBtn" title="Close">&times;</button>
      <div class="col-modal-title">Edit Position</div>
      <div class="col-modal-sub">Select a piece or Eraser below and click squares on the board to edit the position.</div>

      <div class="form-row">
        <select id="posTurnSelect" title="Side to move">
          <option value="w">Turn: White</option>
          <option value="b">Turn: Black</option>
        </select>
        <button type="button" class="mini" id="posStartSetupBtn">Start Pos</button>
        <button type="button" class="mini" id="posClearBoardBtn">Clear</button>
      </div>

      <div class="pos-edit-grid" id="posEditGrid"></div>

      <div class="pos-palette-row" id="posPaletteRow">
        <button type="button" class="pos-piece-btn selected-tool" data-tool="K" title="White King">&#9812;</button>
        <button type="button" class="pos-piece-btn" data-tool="Q" title="White Queen">&#9813;</button>
        <button type="button" class="pos-piece-btn" data-tool="R" title="White Rook">&#9814;</button>
        <button type="button" class="pos-piece-btn" data-tool="B" title="White Bishop">&#9815;</button>
        <button type="button" class="pos-piece-btn" data-tool="N" title="White Knight">&#9816;</button>
        <button type="button" class="pos-piece-btn" data-tool="P" title="White Pawn">&#9817;</button>
        <button type="button" class="pos-piece-btn" data-tool="k" title="Black King">&#9818;</button>
        <button type="button" class="pos-piece-btn" data-tool="q" title="Black Queen">&#9819;</button>
        <button type="button" class="pos-piece-btn" data-tool="r" title="Black Rook">&#9820;</button>
        <button type="button" class="pos-piece-btn" data-tool="b" title="Black Bishop">&#9821;</button>
        <button type="button" class="pos-piece-btn" data-tool="n" title="Black Knight">&#9822;</button>
        <button type="button" class="pos-piece-btn" data-tool="p" title="Black Pawn">&#9823;</button>
        <button type="button" class="pos-piece-btn" data-tool="ERASE" title="Remove piece">&#10005;</button>
      </div>

      <div class="btn-row" style="margin-top:12px;">
        <button type="button" class="primary" style="flex:1;padding:8px 10px;font-weight:600;" id="posApplyBtn">Apply Position</button>
        <button type="button" id="posCancelBtn">Cancel</button>
      </div>
    </div>
  </div>

  <!-- Save Game / Line Modal -->
  <div class="col-modal-backdrop" id="collectionModal" onclick="closeCollectionModal()">
    <div class="col-modal-card" onclick="event.stopPropagation()">
      <button type="button" class="modal-close-x" id="closeColModalXBtn" title="Close">&times;</button>

      <div id="colStepSide">
        <div class="col-modal-title">Save Game / Line</div>
        <div class="col-modal-sub">Is this game or line for <strong>White</strong>, <strong>Black</strong> or <strong>General</strong>?</div>
        <div class="col-side-grid">
          <button type="button" class="primary col-side-btn" id="colPickWhiteBtn">White</button>
          <button type="button" class="primary col-side-btn" id="colPickBlackBtn">Black</button>
          <button type="button" class="primary col-side-btn" id="colPickGeneralBtn" style="grid-column:1 / -1;">General (no side)</button>
        </div>
      </div>

      <div id="colStepCollection" style="display:none;">
        <div class="landing-top" style="margin-bottom:6px;">
          <span class="col-modal-title" id="colChosenSideTitle" style="margin-bottom:0;">White Collection</span>
          <button type="button" class="mini" id="colBackToSideBtn">Side</button>
        </div>
        <div class="col-modal-sub" id="colChosenSideHint">Choose an existing collection or create a new one, and give this game a title.</div>

        <div class="col-field-block" id="colExistingBlock">
          <label class="col-field-label" for="colExistingSelect">Select Existing Collection</label>
          <select id="colExistingSelect"></select>
        </div>

        <div class="col-divider" id="colDividerEl">or create new collection</div>

        <div class="col-field-block" id="colNewNameBlock">
          <label class="col-field-label" for="colNewNameInput">New Collection Name</label>
          <input type="text" id="colNewNameInput" placeholder="e.g. Collection 1" />
        </div>

        <div class="col-field-block" id="colGameTitleBlock">
          <label class="col-field-label" for="colGameTitleInput">Game Title</label>
          <input type="text" id="colGameTitleInput" placeholder="e.g. Ruy Lopez, Catalan..." />
        </div>

        <div class="btn-row" style="margin-top:12px;">
          <button type="button" class="primary" style="flex:1;padding:8px 10px;font-weight:600;" id="colConfirmSaveBtn">Save to Collection</button>
          <button type="button" id="colCancelBtn">Cancel</button>
        </div>
      </div>
    </div>
  </div>

  <!-- Export Scope Modal (Single Line vs Entire Collection) -->
  <div class="col-modal-backdrop" id="exportScopeModal" onclick="closeExportScopeModal()">
    <div class="col-modal-card" onclick="event.stopPropagation()">
      <button type="button" class="modal-close-x" id="closeExportScopeXBtn" title="Close">&times;</button>
      <div class="col-modal-title">Export PGN</div>
      <div class="col-modal-sub" id="exportScopeSub">Would you like to export just this single game/line or the entire collection?</div>
      <div class="landing-stack" style="margin-top:8px;">
        <button type="button" class="landing-main-btn" id="exportSingleLineBtn">
          <span>Current Game / Line Only</span>
          <span class="badge">Single .pgn</span>
        </button>
        <button type="button" class="landing-main-btn primary" id="exportEntireCollectionBtn">
          <span>Entire Collection</span>
          <span class="badge" id="exportCollectionCountBadge" style="color:#dbeafe;">All games</span>
        </button>
      </div>
      <div class="btn-row" style="margin-top:10px;">
        <button type="button" style="width:100%;" id="exportScopeCancelBtn">Cancel</button>
      </div>
    </div>
  </div>

  <div class="theory-popup-toast" id="appToast">Coming soon</div>

  <script>
    const INITIAL_STATE = {{ initial_state | tojson }};
    const LOGGED_IN_USER = {{ logged_in_user | tojson }};
    const GLYPHS = {
      K: "\u2654", Q: "\u2655", R: "\u2656", B: "\u2657", N: "\u2658", P: "\u2659",
      k: "\u265A", q: "\u265B", r: "\u265C", b: "\u265D", n: "\u265E", p: "\u265F"
    };
    const START_BOARD_MAP = {
      a1: "R", b1: "N", c1: "B", d1: "Q", e1: "K", f1: "B", g1: "N", h1: "R",
      a2: "P", b2: "P", c2: "P", d2: "P", e2: "P", f2: "P", g2: "P", h2: "P",
      a7: "p", b7: "p", c7: "p", d7: "p", e7: "p", f7: "p", g7: "p", h7: "p",
      a8: "r", b8: "n", c8: "b", d8: "q", e8: "k", f8: "b", g8: "n", h8: "r"
    };
    const FILES = ["a", "b", "c", "d", "e", "f", "g", "h"];
    const RANKS = ["8", "7", "6", "5", "4", "3", "2", "1"];

    let theoryCurriculum = {
      pawn_structures: {
        title: "Pawn Structures",
        lessons: [
          {
            id: "iqp_structure",
            title: "Isolated Queen's Pawn (IQP)",
            stored_moves: "1. d4 d5 2. c4 e6 3. Nc3 Nf6 4. cxd5 exd5 5. Bg5 Be7 6. e3 c6 7. Bd3 O-O 8. Qc2 Nbd7 9. Nf3 Re8 10. O-O",
            paragraphs: [
              "An Isolated Queen's Pawn (IQP) arises when White holds a pawn on d4 with no friendly pawns on the c- or e-files. Because neighboring pawns cannot defend it, the d4-pawn must be protected by pieces.",
              "In return for this long-term structural weakness, the side with the IQP gains open c- and e-files for the rooks, strong outposts on e5 and c5, and dynamic kingside attacking chances.",
              "When playing with the IQP, avoid unnecessary piece trades and look for a timely d4-d5 break to open lines. When playing against the IQP, blockade the d5-square with a knight and trade down into an endgame."
            ]
          }
        ]
      }
    };

    let state = INITIAL_STATE;
    let flipped = false;
    let panelsHidden = false;
    let selectedSq = null;
    let markedSquares = [];
    let invalidSquareFlash = null;
    let previewBoardOverride = null;
    let revertingInvalidMove = false;
    let autoRepertoireResponse = false;
    let generalOpen = false;
    let whiteOpen = false;
    let blackOpen = false;
    let editingNote = false;
    let isPlaying = false;
    let playTimer = null;
    let playBusy = false;
    let lastExportedPgn = "";
    let currentUsername = (LOGGED_IN_USER || "").trim();
    let isAuthenticated = Boolean(currentUsername);
    let authModeTab = "login";
    let landingChosenSide = "white";
    let landingChosenOpponent = "bot";
    let landingAutoFlipBlack = true;

    let colModalSide = null;
    let posDraftBoard = {};
    let posSelectedTool = "K";

    let appScreenMode = "landing";
    let lastActivityMode = "analysis";
    let hasEnteredActivity = false;
    let menuOverlayOpen = false;
    let pendingPromotionMove = null;
    let gameResultInfo = null;
    let gameOverModalOpen = false;
    let gameOverDelayTimer = null;
    let rematchWaiting = false;
    let rematchDecisionTimer = null;
    let rematchStatusMessage = "";
    let gameBannerMessage = "";
    let lastSeenDeclinedSeq = 0;
    let confirmActionCallback = null;
    let confirmSecondaryCallback = null;

    let twoPlayerPollTimer = null;
    let pollInFlight = false;
    let requestInFlight = false;

    let activeTheoryCategory = "pawn_structures";
    let activeTheoryLessonId = "iqp_structure";
    let userTheorySavedLessons = {};
    let currentHighlighterColor = "#facc15";
    let selectedHighlightIdsForClear = [];
    let theoryPopupTimer = null;

    let authorModeActive = false;
    let authorVerifiedPin = "";
    let authorDraftNewLesson = false;
    let authorFullscreen = false;
    let expandedAuthorMetaField = null;

    const SpeechRecClass = window.SpeechRecognition || window.webkitSpeechRecognition || null;
    let voiceModeActive = false;
    let speechRecognizer = null;
    let voiceSpeaking = false;
    let voiceProcessingMove = false;
    let voiceRestartTimer = null;

    function syncAuthGateUI() {
      document.body.classList.toggle("auth-required", !isAuthenticated);
      const tabLogin = document.getElementById("authTabLoginBtn");
      const tabReg = document.getElementById("authTabRegisterBtn");
      const submitBtn = document.getElementById("authSubmitBtn");
      const subtitle = document.getElementById("authSubtitle");
      const passInput = document.getElementById("authPasswordInput");

      if (tabLogin && tabReg) {
        tabLogin.classList.toggle("active", authModeTab === "login");
        tabReg.classList.toggle("active", authModeTab === "register");
      }
      if (submitBtn) {
        submitBtn.textContent = authModeTab === "register" ? "Create Account & Enter" : "Log In";
      }
      if (subtitle) {
        subtitle.textContent = authModeTab === "register"
          ? "Create a new account to save your theory notes and enter your game workspace."
          : "Log in to your account to access Play Game, Analysis, Train, and Settings.";
      }
      if (passInput) {
        passInput.autocomplete = authModeTab === "register" ? "new-password" : "current-password";
      }
    }

    function setAuthError(msg = "") {
      const el = document.getElementById("authErrorMsg");
      if (el) el.textContent = msg;
    }

    async function handleAuthSubmit(e) {
      e.preventDefault();
      setAuthError("");
      const username = document.getElementById("authUsernameInput").value.trim();
      const password = document.getElementById("authPasswordInput").value;
      const endpoint = authModeTab === "register" ? "/register" : "/login";

      const submitBtn = document.getElementById("authSubmitBtn");
      if (submitBtn) submitBtn.disabled = true;

      try {
        const res = await fetch(endpoint, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ username, password })
        });
        const data = await res.json();
        if (!res.ok || !data || !data.authenticated) {
          setAuthError((data && data.message) || "Authentication failed.");
          return;
        }

        currentUsername = data.username || username;
        isAuthenticated = true;
        appScreenMode = "landing";
        menuOverlayOpen = false;
        hasEnteredActivity = false;
        showLandingStep("main");
        updateLandingGreeting(currentUsername);
        syncTheoryAccountBadge();
        syncAuthGateUI();
        syncMenuClasses();
        document.getElementById("authPasswordInput").value = "";

        const stateRes = await fetch(`/state?room=${encodeURIComponent(roomName())}`, { cache: "no-store" });
        if (stateRes.ok) {
          state = await stateRes.json();
          render();
        }
      } catch (err) {
        setAuthError("Network error. Please try again.");
      } finally {
        if (submitBtn) submitBtn.disabled = false;
      }
    }

    async function handleLogout() {
      stopAutoPlay();
      setVoiceMode(false);
      closeAuthorEditorDrawer();
      try {
        await fetch("/logout", { method: "POST" });
      } catch (e) {}
      isAuthenticated = false;
      currentUsername = "";
      appScreenMode = "landing";
      menuOverlayOpen = false;
      hasEnteredActivity = false;
      authModeTab = "login";
      setAuthError("");
      document.getElementById("authPasswordInput").value = "";
      syncAuthGateUI();
      syncMenuClasses();
      setTimeout(() => {
        const uInp = document.getElementById("authUsernameInput");
        if (uInp) uInp.focus();
      }, 30);
    }

    function syncPanelsVisibilityUI() {
      document.body.classList.toggle("panels-hidden", panelsHidden);
      const panelsCheckbox = document.getElementById("landPanelsToggle");
      if (panelsCheckbox) {
        panelsCheckbox.checked = !panelsHidden;
      }
    }

    function getMyGameSideChar() {
      return landingChosenSide === "black" ? "b" : "w";
    }

    function syncDrawOfferUI() {
      const strip = document.getElementById("drawOfferStrip");
      const textEl = document.getElementById("drawOfferText");
      if (!strip || !textEl) return;

      const offerBy = state.draw_offer_by || null;
      const mySide = getMyGameSideChar();
      const hasOutcome = Boolean(gameResultInfo || state.game_outcome || state.game_over);

      if (appScreenMode === "game" && !hasOutcome && offerBy && offerBy !== mySide) {
        const senderName = offerBy === "w" ? "White" : "Black";
        textEl.textContent = `${senderName} offered a draw.`;
        strip.classList.add("visible");
      } else {
        strip.classList.remove("visible");
      }
    }

    async function sendGameAction(actionName, extra = {}) {
      const payload = await postAction("/game_action", Object.assign({
        action: actionName,
        side: getMyGameSideChar(),
      }, extra));
      if (payload) {
        syncServerGameState(payload, { showFinalMoveFirst: false });
      }
      return payload;
    }

    function syncServerGameState(payload, options = {}) {
      if (!payload) return;

      const seq = Number(payload.game_action_seq || 0);
      if (payload.draw_declined_by && payload.draw_declined_by !== getMyGameSideChar() && seq > lastSeenDeclinedSeq) {
        lastSeenDeclinedSeq = seq;
        const decliner = payload.draw_declined_by === "w" ? "White" : "Black";
        showToastMessage(`${decliner} declined the draw offer`);
      }

      if (payload.game_outcome && typeof payload.game_outcome === "object") {
        const outcome = payload.game_outcome;
        if (!gameResultInfo || gameResultInfo.reason !== outcome.reason || gameResultInfo.result !== outcome.result) {
          stopAutoPlay();
          gameResultInfo = {
            result: outcome.result,
            winner: outcome.winner ?? null,
            reason: outcome.reason || "Game over",
          };
          rematchWaiting = false;
          rematchStatusMessage = "";
          selectedSq = null;
          setGameBanner(`${gameResultInfo.reason} (${gameResultInfo.result})`);
          renderBoard();
          syncMenuClasses();

          clearGameOverDelayTimer();
          if (options.showFinalMoveFirst) {
            gameOverDelayTimer = setTimeout(() => {
              gameOverDelayTimer = null;
              if (appScreenMode === "game" && gameResultInfo) {
                openGameOverModalNow();
              }
            }, 650);
          } else {
            openGameOverModalNow();
          }
        }
      }

      syncDrawOfferUI();
    }

    function syncVoiceModeUI() {
      const conePart = document.getElementById("analysisUpperConePart");
      const coneLabel = document.getElementById("analysisUpperConeLabel");
      if (conePart) {
        conePart.classList.toggle("voice-mode-active", voiceModeActive);
      }
      if (coneLabel) {
        coneLabel.textContent = voiceModeActive ? "Voice: On" : "Voice: Off";
      }
    }

    function sanToSpokenText(sanStr) {
      const cleaned = String(sanStr || "").trim();
      if (!cleaned) return "";
      const isCheck = cleaned.endsWith("+");
      const isMate = cleaned.endsWith("#");
      const core = cleaned.replace(/[+#]+$/, "");
      let spoken = "";

      if (core === "O-O-O") {
        spoken = "castles queenside";
      } else if (core === "O-O") {
        spoken = "castles kingside";
      } else {
        const pieceMap = { K: "king ", Q: "queen ", R: "rook ", B: "bishop ", N: "knight " };
        let prefix = "";
        let rest = core;
        if (rest && pieceMap[rest[0]]) {
          prefix = pieceMap[rest[0]];
          rest = rest.slice(1);
        }
        if (rest.includes("=")) {
          const [basePart, promoSym] = rest.split("=");
          const promoMap = { Q: "queen", R: "rook", B: "bishop", N: "knight" };
          rest = `${basePart} promotes to ${promoMap[(promoSym || "Q").toUpperCase()] || "queen"}`;
        }
        rest = rest.replace(/x/g, " takes ").replace(/([a-h])([1-8])/g, "$1 $2");
        spoken = `${prefix}${rest}`.replace(/\s+/g, " ").trim();
      }

      if (isMate) spoken += ", checkmate";
      else if (isCheck) spoken += ", check";
      return spoken;
    }

    function stopVoiceRecognitionInstance() {
      if (voiceRestartTimer !== null) {
        clearTimeout(voiceRestartTimer);
        voiceRestartTimer = null;
      }
      if (speechRecognizer) {
        try {
          speechRecognizer.onresult = null;
          speechRecognizer.onerror = null;
          speechRecognizer.onend = null;
          speechRecognizer.stop();
        } catch (e) {}
        speechRecognizer = null;
      }
    }

    function scheduleVoiceListenerRestart(delayMs = 260) {
      if (voiceRestartTimer !== null) {
        clearTimeout(voiceRestartTimer);
      }
      voiceRestartTimer = setTimeout(() => {
        voiceRestartTimer = null;
        if (voiceModeActive && !voiceSpeaking && !voiceProcessingMove) {
          startVoiceRecognitionInstance();
        }
      }, delayMs);
    }

    function speakComputerReply(spokenText, displaySan = "") {
      const textToSay = String(spokenText || "").trim();
      if (!textToSay) {
        if (voiceModeActive) {
          scheduleVoiceListenerRestart(180);
        }
        return;
      }

      if (!("speechSynthesis" in window)) {
        if (voiceModeActive) {
          scheduleVoiceListenerRestart(200);
        }
        return;
      }

      try {
        window.speechSynthesis.cancel();
      } catch (e) {}

      voiceSpeaking = true;
      stopVoiceRecognitionInstance();

      const utter = new SpeechSynthesisUtterance(textToSay);
      utter.lang = "en-US";
      utter.rate = 1.02;

      const finishSpeaking = () => {
        voiceSpeaking = false;
        if (voiceModeActive) {
          scheduleVoiceListenerRestart(220);
        }
      };

      utter.onend = finishSpeaking;
      utter.onerror = finishSpeaking;

      try {
        window.speechSynthesis.speak(utter);
      } catch (e) {
        finishSpeaking();
      }
    }

    async function triggerNextBranchFromVoice() {
      voiceProcessingMove = true;
      stopVoiceRecognitionInstance();
      try {
        requestInFlight = true;
        let payload = null;
        try {
          const res = await fetch("/next_branch", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ room: roomName() })
          });
          payload = await res.json();
        } finally {
          requestInFlight = false;
        }

        if (payload) {
          state = payload;
      
    (function setupMoveTreeScrollContainment() {
      const scrollContainers = [
        document.getElementById("movesWrap"),
        document.getElementById("pgnClickableMoves")
      ].filter(Boolean);

      scrollContainers.forEach((wrap) => {
        wrap.addEventListener("wheel", (e) => {
          const maxScroll = wrap.scrollHeight - wrap.clientHeight;
          if (maxScroll <= 0) {
            return;
          }
          const deltaY = e.deltaY || 0;
          if (deltaY === 0) return;

          const atTop = wrap.scrollTop <= 0;
          const atBottom = wrap.scrollTop >= maxScroll - 1;

          const canScrollDownInside = deltaY > 0 && !atBottom;
          const canScrollUpInside = deltaY < 0 && !atTop;

          if (canScrollDownInside || canScrollUpInside) {
            wrap.scrollTop = Math.max(0, Math.min(maxScroll, wrap.scrollTop + deltaY));
            e.preventDefault();
            e.stopPropagation();
          }
        }, { passive: false });
      });
    })();

    if (typeof state.pgn === "string") {
            lastExportedPgn = state.pgn;
          }
          editingNote = false;
          render({ bringTreeIntoView: true });
          if (payload.message) {
            showToastMessage(payload.message);
          }
          const spokenOut = payload.spoken || payload.last_reply_spoken || payload.message || "";
          if (spokenOut) {
            speakComputerReply(spokenOut, payload.reply_san || "");
            return;
          }
        }
      } finally {
        voiceProcessingMove = false;
        if (voiceModeActive && !voiceSpeaking) {
          scheduleVoiceListenerRestart(260);
        }
      }
    }

    async function handleSpokenTranscript(rawTranscript) {
      const spokenRaw = String(rawTranscript || "").trim();
      if (!spokenRaw || !voiceModeActive) return;

      const low = spokenRaw.toLowerCase();

      if (low.includes("stop voice") || low.includes("voice off") || low.includes("turn off voice")) {
        setVoiceMode(false);
        showToastMessage("Voice Mode turned off");
        return;
      }

      if (low.includes("next branch") || low.includes("next line")) {
        await triggerNextBranchFromVoice();
        return;
      }

      if (low === "reset" || low === "restart" || low === "start over") {
        await postAction("/jump_start");
        return;
      }

      if (low === "undo" || low === "take back" || low === "step back" || low === "go back") {
        await postAction("/step_back");
        return;
      }

      if (isModalBlockingInteraction() || pendingPromotionMove || gameResultInfo || state.game_over || state.game_outcome) {
        return;
      }

      voiceProcessingMove = true;
      stopVoiceRecognitionInstance();

      try {
        const prevNodeId = state.node_id;
        await finalizeMove(spokenRaw, { fromVoice: true, bringTreeIntoView: true });

        if (state.node_id !== prevNodeId) {
          const hist = state.san_history || [];
          const lastEntry = hist.length ? hist[hist.length - 1] : null;
          const replySpoken = state.last_reply_spoken || (lastEntry ? sanToSpokenText(lastEntry.san) : "");
          if (replySpoken) {
            speakComputerReply(replySpoken, state.last_reply_san || (lastEntry ? lastEntry.san : ""));
            return;
          }
        }
      } finally {
        voiceProcessingMove = false;
        if (voiceModeActive && !voiceSpeaking) {
          scheduleVoiceListenerRestart(260);
        }
      }
    }

    function startVoiceRecognitionInstance() {
      if (!voiceModeActive || voiceSpeaking || voiceProcessingMove) return;
      if (!SpeechRecClass) {
        voiceModeActive = false;
        syncVoiceModeUI();
        showToastMessage("Speech recognition is not supported in this browser (use Chrome or Edge)");
        return;
      }

      stopVoiceRecognitionInstance();

      const rec = new SpeechRecClass();
      rec.lang = "en-US";
      rec.continuous = false;
      rec.interimResults = false;
      rec.maxAlternatives = 3;

      rec.onresult = async (event) => {
        if (!event.results || !event.results.length) return;
        const result = event.results[event.results.length - 1];
        if (!result.isFinal) return;
        const transcript = (result[0] && result[0].transcript) ? result[0].transcript.trim() : "";
        if (transcript) {
          await handleSpokenTranscript(transcript);
        }
      };

      rec.onerror = (event) => {
        const err = event && event.error ? event.error : "";
        if (err === "not-allowed" || err === "service-not-allowed") {
          voiceModeActive = false;
          stopVoiceRecognitionInstance();
          syncVoiceModeUI();
          showToastMessage("Microphone permission blocked — allow mic access in browser");
          return;
        }
        if (voiceModeActive && !voiceSpeaking && !voiceProcessingMove) {
          scheduleVoiceListenerRestart(400);
        }
      };

      rec.onend = () => {
        if (voiceModeActive && !voiceSpeaking && !voiceProcessingMove) {
          scheduleVoiceListenerRestart(220);
        }
      };

      speechRecognizer = rec;
      try {
        rec.start();
      } catch (e) {
        scheduleVoiceListenerRestart(450);
      }
    }

    function setVoiceMode(enabled) {
      const next = Boolean(enabled);
      if (next && !SpeechRecClass) {
        showToastMessage("Speech recognition requires Chrome or Edge");
        return;
      }

      voiceModeActive = next;
      if (voiceModeActive) {
        if (hasLoadedRepertoireMaterial() && !autoRepertoireResponse) {
          autoRepertoireResponse = true;
          syncAnalysisRookResponseUI();
        }
        syncVoiceModeUI();
        startVoiceRecognitionInstance();
        showToastMessage("Voice Mode ON — speak your moves or say 'next branch'");
      } else {
        voiceSpeaking = false;
        voiceProcessingMove = false;
        try {
          if ("speechSynthesis" in window) window.speechSynthesis.cancel();
        } catch (e) {}
        stopVoiceRecognitionInstance();
        syncVoiceModeUI();
        showToastMessage("Voice Mode OFF");
      }
    }

    function roomName() {
      const p = new URLSearchParams(window.location.search);
      return p.get("room") || state.room || "main";
    }

    function hasLoadedRepertoireMaterial() {
      const hasImportedGames = Array.isArray(state.pgn_games) && state.pgn_games.length > 0;
      return Boolean(state.active_repertoire || state.repertoire_practice_active || hasImportedGames);
    }

    function isFreeEditEnabled() {
      return Boolean(state.free_edit_mode);
    }

    function syncAnalysisRookResponseUI() {
      const partEl = document.getElementById("analysisUpperPlinthPart");
      const labelEl = document.getElementById("analysisUpperPlinthLabel");
      if (labelEl) {
        labelEl.textContent = autoRepertoireResponse ? "Auto Response" : "Manual Response";
      }
      if (partEl) {
        partEl.classList.toggle("auto-mode-active", autoRepertoireResponse);
      }

      const modeBtn = document.getElementById("freeEditToggleBtn");
      if (modeBtn) {
        modeBtn.textContent = isFreeEditEnabled() ? "Mode: Free Edit / Explore" : "Mode: Strict Line";
        modeBtn.classList.toggle("active-toggle", isFreeEditEnabled());
      }

      const saveGameBtn = document.getElementById("saveGameChangesBtn");
      if (saveGameBtn) {
        const hasOpenCollectionGame = Boolean(
          state.active_repertoire &&
          state.active_repertoire.name &&
          typeof state.current_game_index === "number" &&
          state.current_game_index >= 0
        );
        saveGameBtn.style.display = hasOpenCollectionGame ? "inline-block" : "none";
      }

      const delMoveBtn = document.getElementById("deleteMoveBtn");
      if (delMoveBtn) {
        delMoveBtn.disabled = !state.node_id || (state.move_index || 0) <= 0;
      }

      syncVoiceModeUI();
    }

    function clearPlayTimer() {
      if (playTimer !== null) {
        clearTimeout(playTimer);
        playTimer = null;
      }
    }

    function clearRematchTimer() {
      if (rematchDecisionTimer !== null) {
        clearTimeout(rematchDecisionTimer);
        rematchDecisionTimer = null;
      }
    }

    function clearGameOverDelayTimer() {
      if (gameOverDelayTimer !== null) {
        clearTimeout(gameOverDelayTimer);
        gameOverDelayTimer = null;
      }
    }

    function stopAutoPlay() {
      isPlaying = false;
      playBusy = false;
      clearPlayTimer();
      const btn = document.getElementById("playPauseBtn");
      if (btn) {
        btn.innerHTML = "&#9654;";
        btn.classList.remove("playing");
      }
    }

    function scheduleNextAutoStep() {
      clearPlayTimer();
      if (!isPlaying) return;
      playTimer = setTimeout(async () => {
        if (!isPlaying || playBusy) return;
        playBusy = true;
        const prevNode = state.node_id;
        try {
          await postAction("/step_forward", {}, { keepAutoPlay: true, scrollMoveTree: true });
        } finally {
          playBusy = false;
        }
        if (!isPlaying) return;
        if (state.node_id === prevNode) {
          stopAutoPlay();
          return;
        }
        scheduleNextAutoStep();
      }, 900);
    }

    function startAutoPlay() {
      if (isPlaying) return;
      isPlaying = true;
      const btn = document.getElementById("playPauseBtn");
      btn.innerHTML = "&#10074;&#10074;";
      btn.classList.add("playing");
      scheduleNextAutoStep();
    }

    function toggleAutoPlay() {
      if (isPlaying) {
        stopAutoPlay();
      } else {
        startAutoPlay();
      }
    }

    function setGameBanner(msg = "") {
      gameBannerMessage = msg || "";
      const el = document.getElementById("gameBannerStrip");
      if (!el) return;
      el.textContent = gameBannerMessage;
      el.classList.toggle("has-msg", Boolean(gameBannerMessage));
    }

    function isModalBlockingInteraction() {
      return (
        !isAuthenticated ||
        appScreenMode === "landing" ||
        menuOverlayOpen ||
        document.getElementById("collectionModal").classList.contains("open") ||
        document.getElementById("exportScopeModal").classList.contains("open") ||
        document.getElementById("positionEditorModal").classList.contains("open") ||
        document.getElementById("confirmModal").classList.contains("open") ||
        gameOverModalOpen ||
        document.getElementById("promotionModal").classList.contains("open") ||
        document.getElementById("authorPinModal").classList.contains("open")
      );
    }

    function renderPosEditGrid() {
      const grid = document.getElementById("posEditGrid");
      if (!grid) return;
      grid.innerHTML = "";
      const ranks = flipped ? [...RANKS].reverse() : RANKS;
      const files = flipped ? [...FILES].reverse() : FILES;

      ranks.forEach((r, rIdx) => {
        files.forEach((f, fIdx) => {
          const sq = `${f}${r}`;
          const cell = document.createElement("div");
          cell.className = `pos-edit-sq ${(rIdx + fIdx) % 2 === 0 ? "light" : "dark"}`;
          const sym = posDraftBoard[sq];
          if (sym) {
            cell.textContent = GLYPHS[sym] || sym;
          }
          cell.onclick = () => {
            if (posSelectedTool === "ERASE") {
              delete posDraftBoard[sq];
            } else {
              posDraftBoard[sq] = posSelectedTool;
            }
            renderPosEditGrid();
          };
          grid.appendChild(cell);
        });
      });
    }

    function openPositionEditor() {
      posDraftBoard = Object.assign({}, state.board || {});
      document.getElementById("posTurnSelect").value = state.turn === "b" ? "b" : "w";
      posSelectedTool = "K";
      document.querySelectorAll(".pos-piece-btn").forEach(b => {
        b.classList.toggle("selected-tool", b.getAttribute("data-tool") === posSelectedTool);
      });
      renderPosEditGrid();
      document.getElementById("positionEditorModal").classList.add("open");
      syncMenuClasses();
    }

    function closePositionEditor() {
      document.getElementById("positionEditorModal").classList.remove("open");
      syncMenuClasses();
    }

    let colModalMode = "single";

    function openCollectionModal(mode = "single") {
      const games = Array.isArray(state.pgn_games) ? state.pgn_games : [];
      if (mode === "bulk") {
        if (!games.length) {
          showToastMessage("Import a PGN collection first");
          return;
        }
      } else if (mode !== "create") {
        const hasMoves = Array.isArray(state.move_tree) && state.move_tree.length > 0;
        const hasCustomFen = Boolean(state.has_fen);
        if (!hasMoves && !hasCustomFen) {
          showToastMessage("Play or import moves before saving to a collection");
          return;
        }
      }

      colModalMode = mode;
      colModalSide = null;
      document.getElementById("colStepSide").style.display = "block";
      document.getElementById("colStepCollection").style.display = "none";

      const titleEl = document.querySelector("#colStepSide .col-modal-title");
      const subEl = document.querySelector("#colStepSide .col-modal-sub");
      if (titleEl && subEl) {
        if (mode === "bulk") {
          titleEl.textContent = `Save Entire Collection (${games.length} Games)`;
          subEl.innerHTML = `Save all <strong>${games.length}</strong> imported games to <strong>White</strong>, <strong>Black</strong> or <strong>General</strong>?`;
        } else if (mode === "create") {
          titleEl.textContent = "Create Collection";
          subEl.innerHTML = "Create a new <strong>General</strong>, <strong>White</strong> or <strong>Black</strong> collection?";
        } else {
          titleEl.textContent = "Save Game / Line";
          subEl.innerHTML = "Save this game or line into a <strong>General</strong>, <strong>White</strong> or <strong>Black</strong> collection?";
        }
      }

      document.getElementById("colNewNameInput").value = "";
      document.getElementById("colGameTitleInput").value = "";

      document.getElementById("collectionModal").classList.add("open");
      syncMenuClasses();
    }

    function closeCollectionModal() {
      window.prefillGameTitle = "";
      colModalSide = null;
      colModalMode = "single";
      document.getElementById("collectionModal").classList.remove("open");
      syncMenuClasses();
    }

    function showCollectionStepForSide(side) {
      colModalSide = side;
      const sideLabel = side === "black" ? "Black" : (side === "general" ? "General" : "White");
      const gamesCount = Array.isArray(state.pgn_games) ? state.pgn_games.length : 0;
      const isBulk = colModalMode === "bulk";
      const isCreate = colModalMode === "create";
      const showExisting = !isCreate;
      const showNewName = isBulk || isCreate;
      document.getElementById("colExistingBlock").style.display = showExisting ? "block" : "none";
      document.getElementById("colDividerEl").style.display = isBulk ? "block" : "none";
      document.getElementById("colNewNameBlock").style.display = showNewName ? "block" : "none";

      document.getElementById("colStepSide").style.display = "none";
      document.getElementById("colStepCollection").style.display = "block";
      document.getElementById("colChosenSideTitle").textContent = isBulk
        ? `Save ${gamesCount} Games to ${sideLabel}`
        : (isCreate ? `New ${sideLabel} Collection` : `${sideLabel} Collection`);
      document.getElementById("colChosenSideHint").textContent = isBulk
        ? `Pick an existing ${sideLabel} collection to append all ${gamesCount} games into, or enter a new collection name.`
        : (isCreate
          ? `Name the new ${sideLabel} collection, then give this game or line a title. It becomes the first game in the collection.`
          : `Save as an individual game in ${sideLabel}, or pick a collection to add it to. Then give this game or line a name.`);

      const boardHasGame = (Array.isArray(state.move_tree) && state.move_tree.length > 0) || Boolean(state.has_fen);
      const gameTitleBlock = document.getElementById("colGameTitleBlock");
      if (gameTitleBlock) {
        gameTitleBlock.style.display = (isBulk || (isCreate && !boardHasGame)) ? "none" : "block";
      }
      if (isCreate && !boardHasGame) {
        document.getElementById("colChosenSideHint").textContent =
          `The board is empty, so this creates an empty ${sideLabel} collection. You can add games to it later with Save Game / Line.`;
      }

      const confirmBtn = document.getElementById("colConfirmSaveBtn");
      if (confirmBtn) {
        confirmBtn.textContent = isBulk ? `Save All ${gamesCount} Games` : (isCreate ? "Create & Save" : "Save");
      }

      const selectEl = document.getElementById("colExistingSelect");
      const list = ((state.repertoires && state.repertoires[side]) || []).filter(it => it.kind !== "game");
      selectEl.innerHTML = "";
      selectEl.disabled = false;
      const activeName = state.active_repertoire && state.active_repertoire.side === side
        ? state.active_repertoire.name
        : "";

      if (!isBulk) {
        const soloOpt = document.createElement("option");
        soloOpt.value = "__game__";
        soloOpt.textContent = "Individual game (not in a collection)";
        selectEl.appendChild(soloOpt);
      } else {
        const placeholderOpt = document.createElement("option");
        placeholderOpt.value = "";
        placeholderOpt.textContent = list.length ? `-- Select ${sideLabel} collection --` : `No ${sideLabel} collections yet — type a new name below`;
        selectEl.appendChild(placeholderOpt);
      }
      list.forEach(item => {
        const opt = document.createElement("option");
        opt.value = item.name;
        const gCount = item.game_count || 1;
        opt.textContent = `Collection: ${item.name} (${gCount} game${gCount === 1 ? "" : "s"})`;
        selectEl.appendChild(opt);
      });
      if (!isBulk) {
        selectEl.value = (activeName && list.some(it => it.name === activeName)) ? activeName : "__game__";
      }

      if (isBulk) {
        const nameBox = document.getElementById("colNewNameInput");
        if (!nameBox.value.trim() && window.lastImportedName) nameBox.value = window.lastImportedName;
        nameBox.focus();
      } else if (isCreate) {
        document.getElementById("colNewNameInput").focus();
      } else {
        if (window.prefillGameTitle) {
          document.getElementById("colGameTitleInput").value = window.prefillGameTitle;
        }
        document.getElementById("colGameTitleInput").focus();
      }
    }

    function getStateSignature(payload) {
      if (!payload) return "";
      const lastMv = Array.isArray(payload.last_move) ? payload.last_move.join("-") : "";
      const outcomeSig = payload.game_outcome ? `${payload.game_outcome.result}:${payload.game_outcome.reason}` : "";
      return [
        payload.node_id || "",
        payload.move_index ?? 0,
        payload.total_moves ?? 0,
        payload.turn || "",
        lastMv,
        payload.game_over ? "1" : "0",
        payload.result || "",
        payload.status || "",
        payload.current_game_index ?? -1,
        (payload.pgn_games || []).length,
        payload.free_edit_mode ? "1" : "0",
        payload.draw_offer_by || "",
        payload.draw_declined_by || "",
        payload.game_action_seq ?? 0,
        outcomeSig
      ].join("|");
    }

    function shouldPollTwoPlayerState() {
      return (
        isAuthenticated &&
        appScreenMode === "game" &&
        landingChosenOpponent === "human" &&
        !isModalBlockingInteraction() &&
        !pendingPromotionMove
      );
    }

    function syncTwoPlayerPolling() {
      if (shouldPollTwoPlayerState()) {
        if (twoPlayerPollTimer === null) {
          twoPlayerPollTimer = setInterval(async () => {
            if (!shouldPollTwoPlayerState() || pollInFlight || requestInFlight) return;
            pollInFlight = true;
            try {
              const res = await fetch(`/state?room=${encodeURIComponent(roomName())}`, { cache: "no-store" });
              if (!res.ok) return;
              const nextState = await res.json();
              if (!shouldPollTwoPlayerState() || requestInFlight) return;
              if (getStateSignature(nextState) !== getStateSignature(state)) {
                state = nextState;
                if (typeof state.pgn === "string") {
                  lastExportedPgn = state.pgn;
                }
                if (selectedSq) {
                  const board = state.board || {};
                  const piece = board[selectedSq];
                  const expectedChar = landingChosenSide === "white" ? "w" : "b";
                  const isOwn = piece && ((expectedChar === "w" && piece === piece.toUpperCase()) || (expectedChar === "b" && piece === piece.toLowerCase()));
                  if (!isOwn || state.turn !== expectedChar) {
                    selectedSq = null;
                  }
                }
                render();
                syncServerGameState(nextState, { showFinalMoveFirst: true });
                checkAutomaticGameOutcome({ showFinalMoveFirst: true });
              }
            } catch (e) {
            } finally {
              pollInFlight = false;
            }
          }, 1500);
        }
      } else if (twoPlayerPollTimer !== null) {
        clearInterval(twoPlayerPollTimer);
        twoPlayerPollTimer = null;
      }
    }

    function syncRookShaftLabels() {
      const inGame = appScreenMode === "game";
      document.querySelectorAll("#rookWidget [data-rook-section='shaft'] .rook-label").forEach(txt => {
        txt.textContent = "Best Move";
      });
      document.querySelectorAll(".rook-widget.game-side-rook [data-rook-section='shaft'] .rook-label").forEach(txt => {
        txt.textContent = inGame ? "Coming soon" : "Best Move";
      });
      syncAnalysisRookResponseUI();
    }

    function hasExplicitCastlingRight(fenStr, rightChar) {
      if (!fenStr || typeof fenStr !== "string") return false;
      const parts = fenStr.trim().split(/\s+/);
      if (parts.length < 3) return false;
      const castlingField = parts[2];
      return castlingField !== "-" && castlingField.includes(rightChar);
    }

    function isSquareAttackedByOpponent(boardMap, targetSq, oppColor) {
      if (!boardMap || !targetSq || !/^[a-h][1-8]$/.test(targetSq)) return false;
      const fIdx = FILES.indexOf(targetSq[0]);
      const rIdx = parseInt(targetSq[1], 10) - 1;
      if (fIdx < 0 || rIdx < 0) return false;

      const isOpp = (sym) => {
        if (!sym) return false;
        return oppColor === "w" ? sym === sym.toUpperCase() : sym === sym.toLowerCase();
      };
      const pieceKind = (sym) => (sym ? sym.toLowerCase() : "");

      // Pawn attacks (pawn attacks toward higher rank for white, lower rank for black)
      const pawnRankStep = oppColor === "w" ? -1 : 1;
      for (const df of [-1, 1]) {
        const pf = fIdx + df;
        const pr = rIdx + pawnRankStep;
        if (pf >= 0 && pf < 8 && pr >= 0 && pr < 8) {
          const pSq = `${FILES[pf]}${pr + 1}`;
          const sym = boardMap[pSq];
          if (isOpp(sym) && pieceKind(sym) === "p") return true;
        }
      }

      // Knight attacks
      const knightJumps = [
        [-2, -1], [-2, 1], [-1, -2], [-1, 2],
        [1, -2], [1, 2], [2, -1], [2, 1]
      ];
      for (const [df, dr] of knightJumps) {
        const nf = fIdx + df;
        const nr = rIdx + dr;
        if (nf >= 0 && nf < 8 && nr >= 0 && nr < 8) {
          const nSq = `${FILES[nf]}${nr + 1}`;
          const sym = boardMap[nSq];
          if (isOpp(sym) && pieceKind(sym) === "n") return true;
        }
      }

      // Orthogonal rays: rook / queen
      const orthoDirs = [[1, 0], [-1, 0], [0, 1], [0, -1]];
      for (const [df, dr] of orthoDirs) {
        let cf = fIdx + df;
        let cr = rIdx + dr;
        while (cf >= 0 && cf < 8 && cr >= 0 && cr < 8) {
          const cSq = `${FILES[cf]}${cr + 1}`;
          const sym = boardMap[cSq];
          if (sym) {
            if (isOpp(sym) && (pieceKind(sym) === "r" || pieceKind(sym) === "q")) return true;
            break;
          }
          cf += df;
          cr += dr;
        }
      }

      // Diagonal rays: bishop / queen
      const diagDirs = [[1, 1], [1, -1], [-1, 1], [-1, -1]];
      for (const [df, dr] of diagDirs) {
        let cf = fIdx + df;
        let cr = rIdx + dr;
        while (cf >= 0 && cf < 8 && cr >= 0 && cr < 8) {
          const cSq = `${FILES[cf]}${cr + 1}`;
          const sym = boardMap[cSq];
          if (sym) {
            if (isOpp(sym) && (pieceKind(sym) === "b" || pieceKind(sym) === "q")) return true;
            break;
          }
          cf += df;
          cr += dr;
        }
      }

      // Adjacent king attacks
      for (let df = -1; df <= 1; df++) {
        for (let dr = -1; dr <= 1; dr++) {
          if (df === 0 && dr === 0) continue;
          const kf = fIdx + df;
          const kr = rIdx + dr;
          if (kf >= 0 && kf < 8 && kr >= 0 && kr < 8) {
            const kSq = `${FILES[kf]}${kr + 1}`;
            const sym = boardMap[kSq];
            if (isOpp(sym) && pieceKind(sym) === "k") return true;
          }
        }
      }

      return false;
    }

    function getLegalCastlingUciForVisualSide(visualSide) {
      if (appScreenMode !== "game" || gameResultInfo || state.game_over || state.game_outcome) return null;
      const mySideChar = landingChosenSide === "black" ? "b" : "w";
      if (state.turn !== mySideChar) return null;

      const legal = state.legal_moves || [];
      const turn = state.turn;
      const boardMap = state.board || {};
      const fenStr = state.fen || "";
      if (!turn || !legal.length) return null;

      const boardSideOnVisualSide =
        visualSide === "left"
          ? (flipped ? "kingside" : "queenside")
          : (flipped ? "queenside" : "kingside");

      const wingSpecs = {
        w: {
          kingside: {
            rightChar: "K",
            kingFrom: "e1",
            kingSym: "K",
            rookFrom: "h1",
            rookSym: "R",
            pathEmpty: ["f1", "g1"],
            kingSafeCheck: ["e1", "f1", "g1"],
            uciCandidates: ["e1g1", "e1h1"],
          },
          queenside: {
            rightChar: "Q",
            kingFrom: "e1",
            kingSym: "K",
            rookFrom: "a1",
            rookSym: "R",
            pathEmpty: ["b1", "c1", "d1"],
            kingSafeCheck: ["e1", "d1", "c1"],
            uciCandidates: ["e1c1", "e1a1"],
          },
        },
        b: {
          kingside: {
            rightChar: "k",
            kingFrom: "e8",
            kingSym: "k",
            rookFrom: "h8",
            rookSym: "r",
            pathEmpty: ["f8", "g8"],
            kingSafeCheck: ["e8", "f8", "g8"],
            uciCandidates: ["e8g8", "e8h8"],
          },
          queenside: {
            rightChar: "q",
            kingFrom: "e8",
            kingSym: "k",
            rookFrom: "a8",
            rookSym: "r",
            pathEmpty: ["b8", "c8", "d8"],
            kingSafeCheck: ["e8", "d8", "c8"],
            uciCandidates: ["e8c8", "e8a8"],
          },
        },
      };

      const spec = wingSpecs[turn] && wingSpecs[turn][boardSideOnVisualSide];
      if (!spec) return null;

      // Must explicitly have castling right in FEN and matching king/rook on home squares
      if (!hasExplicitCastlingRight(fenStr, spec.rightChar)) return null;
      if (boardMap[spec.kingFrom] !== spec.kingSym) return null;
      if (boardMap[spec.rookFrom] !== spec.rookSym) return null;

      // All squares between king and rook must be empty
      for (const emptySq of spec.pathEmpty) {
        if (boardMap[emptySq]) return null;
      }

      // King cannot castle out of, through, or into check
      const oppColor = turn === "w" ? "b" : "w";
      for (const checkSq of spec.kingSafeCheck) {
        if (isSquareAttackedByOpponent(boardMap, checkSq, oppColor)) return null;
      }

      for (const uci of spec.uciCandidates) {
        if (legal.includes(uci)) {
          return uci;
        }
      }
      return null;
    }

    function syncGameSideRooksState() {
      const leftRook = document.getElementById("gameLeftRook");
      const rightRook = document.getElementById("gameRightRook");
      if (!leftRook || !rightRook) return;

      const leftUci = getLegalCastlingUciForVisualSide("left");
      const rightUci = getLegalCastlingUciForVisualSide("right");

      leftRook.classList.toggle("castle-unlocked", Boolean(leftUci));
      leftRook.classList.toggle("castle-locked", !leftUci);

      rightRook.classList.toggle("castle-unlocked", Boolean(rightUci));
      rightRook.classList.toggle("castle-locked", !rightUci);
    }

    function syncMenuClasses() {
      const showCloseX = isAuthenticated && hasEnteredActivity && (menuOverlayOpen || appScreenMode === "landing");
      document.body.classList.toggle("landing-mode", isAuthenticated && appScreenMode === "landing");
      document.body.classList.toggle("game-mode", isAuthenticated && appScreenMode === "game");
      document.body.classList.toggle("theory-mode", isAuthenticated && appScreenMode === "theory");
      document.body.classList.toggle("menu-open", showCloseX);
      document.body.classList.toggle("menu-locked", isModalBlockingInteraction());
      syncPanelsVisibilityUI();
      syncRookShaftLabels();
      syncGameSideRooksState();
      syncDrawOfferUI();
      syncTwoPlayerPolling();
    }

    function openMenuFromCurrentView() {
      if (!isAuthenticated) {
        syncAuthGateUI();
        return;
      }
      const dd = document.getElementById("theoryColorDropdown");
      if (dd) dd.classList.remove("open");
      const sel = window.getSelection();
      if (sel && sel.removeAllRanges) sel.removeAllRanges();
      menuOverlayOpen = true;
      updateLandingGreeting(currentUsername);
      showLandingStep("main");
      syncMenuClasses();
    }

    function closeMenuOverlay() {
      menuOverlayOpen = false;
      if (appScreenMode === "landing" && hasEnteredActivity) {
        appScreenMode = lastActivityMode || "analysis";
      }
      syncMenuClasses();
    }

    function openConfirmModal(title, message, primaryLabel, onPrimary, secondaryLabel = "No", onSecondary = null) {
      confirmActionCallback = onPrimary;
      confirmSecondaryCallback = onSecondary;
      document.getElementById("confirmModalTitle").textContent = title;
      document.getElementById("confirmModalMessage").textContent = message;
      document.getElementById("confirmPrimaryBtn").textContent = primaryLabel;
      document.getElementById("confirmSecondaryBtn").textContent = secondaryLabel;
      document.getElementById("confirmModal").classList.add("open");
      syncMenuClasses();
    }

    function closeConfirmModal() {
      confirmActionCallback = null;
      confirmSecondaryCallback = null;
      document.getElementById("confirmModal").classList.remove("open");
      syncMenuClasses();
    }

    function escapeHtml(str) {
      return String(str || "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;");
    }

    function showToastMessage(msg = "Coming soon") {
      const toast = document.getElementById("appToast") || document.getElementById("theoryPopupToast");
      if (!toast) return;
      toast.textContent = msg;
      toast.classList.add("show");
      if (theoryPopupTimer !== null) {
        clearTimeout(theoryPopupTimer);
      }
      theoryPopupTimer = setTimeout(() => {
        toast.classList.remove("show");
      }, 2400);
    }

    function showTheoryPopup(msg = "Highlight not specified") {
      showToastMessage(msg);
    }

    (function setupAnalysisRookWidget() {
      const rookEl = document.getElementById("rookWidget");
      if (!rookEl) return;

      let dragInfo = null;
      let suppressNextClick = false;

      rookEl.addEventListener("mousedown", (e) => {
        if (e.button !== 0 || isModalBlockingInteraction()) return;
        const rect = rookEl.getBoundingClientRect();
        dragInfo = {
          startX: e.clientX,
          startY: e.clientY,
          origLeft: rect.left,
          origTop: rect.top,
          moved: false
        };
        e.preventDefault();
      });

      document.addEventListener("mousemove", (e) => {
        if (!dragInfo) return;
        const dx = e.clientX - dragInfo.startX;
        const dy = e.clientY - dragInfo.startY;
        if (!dragInfo.moved && Math.hypot(dx, dy) > 5) {
          dragInfo.moved = true;
          rookEl.classList.add("dragging");
        }
        if (dragInfo.moved) {
          const rect = rookEl.getBoundingClientRect();
          const maxLeft = Math.max(0, window.innerWidth - rect.width);
          const maxTop = Math.max(0, window.innerHeight - rect.height);
          const nextLeft = Math.max(0, Math.min(maxLeft, dragInfo.origLeft + dx));
          const nextTop = Math.max(0, Math.min(maxTop, dragInfo.origTop + dy));
          rookEl.style.left = `${nextLeft}px`;
          rookEl.style.top = `${nextTop}px`;
          rookEl.style.right = "auto";
        }
      });

      document.addEventListener("mouseup", () => {
        if (!dragInfo) return;
        const wasMoved = dragInfo.moved;
        dragInfo = null;
        rookEl.classList.remove("dragging");
        if (wasMoved) {
          suppressNextClick = true;
          setTimeout(() => { suppressNextClick = false; }, 0);
        }
      });

      rookEl.querySelectorAll("[data-rook-section]").forEach(secEl => {
        secEl.addEventListener("click", async (e) => {
          e.stopPropagation();
          if (suppressNextClick || isModalBlockingInteraction()) return;
          const section = secEl.getAttribute("data-rook-section");

          if (section === "shaft") {
            if (appScreenMode === "game") {
              showToastMessage("Coming soon");
              return;
            }
            if (gameResultInfo || state.game_over || state.game_outcome) return;
            await postAction("/stockfish_move");
          } else if (section === "upper-cone") {
            setVoiceMode(!voiceModeActive);
          } else if (section === "upper-plinth") {
            autoRepertoireResponse = !autoRepertoireResponse;
            syncAnalysisRookResponseUI();
            if (autoRepertoireResponse) {
              if (!hasLoadedRepertoireMaterial()) {
                showToastMessage("Auto Response ON — import a PGN or load a repertoire first");
              } else if (isFreeEditEnabled()) {
                showToastMessage("Auto Response enabled (switch from Free Edit to Strict Line to auto-reply)");
              } else {
                const payload = await postAction("/auto_reply", {}, { bringTreeIntoView: true });
                if (payload && payload.repertoire_ok) {
                  if (payload.message) {
                    showToastMessage(payload.message);
                  }
                  if (voiceModeActive && payload.reply_spoken) {
                    speakComputerReply(payload.reply_spoken, payload.reply_san || "");
                  }
                } else if (payload && payload.message) {
                  showToastMessage(payload.message);
                } else {
                  showToastMessage("Auto Response enabled");
                }
              }
            } else {
              showToastMessage("Manual Response enabled");
            }
          } else {
            showToastMessage("Coming soon");
          }
        });
      });
    })();

    (function setupGameSideRooks() {
      const rooks = document.querySelectorAll(".rook-widget.game-side-rook");
      if (!rooks.length) return;

      let activeCastleDrag = null;
      let suppressCastleClick = false;

      function isPointerOverBoard(clientX, clientY) {
        const boardEl = document.getElementById("board");
        if (!boardEl) return false;
        const r = boardEl.getBoundingClientRect();
        return clientX >= r.left - 12 && clientX <= r.right + 12 && clientY >= r.top - 12 && clientY <= r.bottom + 12;
      }

      rooks.forEach(rookEl => {
        const visualSide = rookEl.getAttribute("data-castle-side") || "left";

        rookEl.addEventListener("mousedown", (e) => {
          if (e.button !== 0 || appScreenMode !== "game" || isModalBlockingInteraction()) return;
          const rect = rookEl.getBoundingClientRect();
          activeCastleDrag = {
            rookEl,
            visualSide,
            startX: e.clientX,
            startY: e.clientY,
            origLeft: rect.left,
            origTop: rect.top,
            moved: false
          };
          e.preventDefault();
        });

        rookEl.querySelectorAll("[data-rook-section]").forEach(secEl => {
          secEl.addEventListener("click", async (e) => {
            e.stopPropagation();
            if (suppressCastleClick || appScreenMode !== "game" || isModalBlockingInteraction()) return;
            const castleUci = getLegalCastlingUciForVisualSide(visualSide);
            if (castleUci) {
              await finalizeMove(castleUci);
            } else {
              showToastMessage("Coming soon");
            }
          });
        });
      });

      document.addEventListener("mousemove", (e) => {
        if (!activeCastleDrag) return;
        const dx = e.clientX - activeCastleDrag.startX;
        const dy = e.clientY - activeCastleDrag.startY;
        const { rookEl } = activeCastleDrag;
        const boardEl = document.getElementById("board");

        if (!activeCastleDrag.moved && Math.hypot(dx, dy) > 6) {
          activeCastleDrag.moved = true;
          rookEl.classList.add("dragging-castle");
          rookEl.style.left = `${activeCastleDrag.origLeft}px`;
          rookEl.style.top = `${activeCastleDrag.origTop}px`;
          rookEl.style.right = "auto";
        }

        if (activeCastleDrag.moved) {
          const rect = rookEl.getBoundingClientRect();
          const maxLeft = Math.max(0, window.innerWidth - rect.width);
          const maxTop = Math.max(0, window.innerHeight - rect.height);
          const nextLeft = Math.max(0, Math.min(maxLeft, activeCastleDrag.origLeft + dx));
          const nextTop = Math.max(0, Math.min(maxTop, activeCastleDrag.origTop + dy));
          rookEl.style.left = `${nextLeft}px`;
          rookEl.style.top = `${nextTop}px`;

          if (boardEl) {
            boardEl.classList.toggle("castle-drop-target", isPointerOverBoard(e.clientX, e.clientY));
          }
        }
      });

      document.addEventListener("mouseup", async (e) => {
        if (!activeCastleDrag) return;
        const { rookEl, visualSide, origLeft, origTop, moved } = activeCastleDrag;
        activeCastleDrag = null;

        const boardEl = document.getElementById("board");
        if (boardEl) boardEl.classList.remove("castle-drop-target");
        rookEl.classList.remove("dragging-castle");

        if (moved) {
          suppressCastleClick = true;
          setTimeout(() => { suppressCastleClick = false; }, 0);

          const droppedOnBoard = isPointerOverBoard(e.clientX, e.clientY);
          rookEl.style.left = `${origLeft}px`;
          rookEl.style.top = `${origTop}px`;

          if (droppedOnBoard) {
            const castleUci = getLegalCastlingUciForVisualSide(visualSide);
            if (castleUci) {
              await finalizeMove(castleUci);
            } else {
              showToastMessage("Castling not legal right now");
            }
          }
        }
      });
    })();

    (function setupAuthorEditorDragAndResize() {
      const drawer = document.getElementById("authorEditorDrawer");
      const dragHeader = document.getElementById("authorDragHeader");
      if (!drawer || !dragHeader) return;

      let dragState = null;
      let resizeState = null;

      dragHeader.addEventListener("mousedown", (e) => {
        if (authorFullscreen || e.button !== 0 || e.target.closest("button")) return;
        const rect = drawer.getBoundingClientRect();
        dragState = {
          startX: e.clientX,
          startY: e.clientY,
          origLeft: rect.left,
          origTop: rect.top
        };
        e.preventDefault();
      });

      drawer.querySelectorAll("[data-resize]").forEach(handle => {
        handle.addEventListener("mousedown", (e) => {
          if (authorFullscreen || e.button !== 0) return;
          const dir = handle.getAttribute("data-resize");
          const rect = drawer.getBoundingClientRect();
          resizeState = {
            dir,
            startX: e.clientX,
            startY: e.clientY,
            origLeft: rect.left,
            origTop: rect.top,
            origWidth: rect.width,
            origHeight: rect.height
          };
          e.preventDefault();
          e.stopPropagation();
        });
      });

      document.addEventListener("mousemove", (e) => {
        if (dragState) {
          const dx = e.clientX - dragState.startX;
          const dy = e.clientY - dragState.startY;
          const rect = drawer.getBoundingClientRect();
          const maxLeft = Math.max(0, window.innerWidth - rect.width);
          const maxTop = Math.max(0, window.innerHeight - rect.height);
          drawer.style.left = `${Math.max(0, Math.min(maxLeft, dragState.origLeft + dx))}px`;
          drawer.style.top = `${Math.max(0, Math.min(maxTop, dragState.origTop + dy))}px`;
        } else if (resizeState) {
          const dx = e.clientX - resizeState.startX;
          const dy = e.clientY - resizeState.startY;
          const { dir, origLeft, origTop, origWidth, origHeight } = resizeState;
          const minW = 360;
          const minH = 280;

          let newLeft = origLeft;
          let newTop = origTop;
          let newWidth = origWidth;
          let newHeight = origHeight;

          if (dir.includes("e")) {
            newWidth = Math.max(minW, origWidth + dx);
          }
          if (dir.includes("w")) {
            const candidateW = origWidth - dx;
            if (candidateW >= minW) {
              newWidth = candidateW;
              newLeft = origLeft + dx;
            }
          }
          if (dir.includes("s")) {
            newHeight = Math.max(minH, origHeight + dy);
          }
          if (dir.includes("n")) {
            const candidateH = origHeight - dy;
            if (candidateH >= minH) {
              newHeight = candidateH;
              newTop = origTop + dy;
            }
          }

          drawer.style.left = `${Math.max(0, newLeft)}px`;
          drawer.style.top = `${Math.max(0, newTop)}px`;
          drawer.style.width = `${newWidth}px`;
          drawer.style.height = `${newHeight}px`;
        }
      });

      document.addEventListener("mouseup", () => {
        dragState = null;
        resizeState = null;
      });
    })();

    function getCurrentLessonObject() {
      const cat = theoryCurriculum[activeTheoryCategory];
      if (!cat || !Array.isArray(cat.lessons) || !cat.lessons.length) return null;
      return cat.lessons.find(l => l.id === activeTheoryLessonId) || cat.lessons[0];
    }

    function getCurrentUserLessonRecord(lessonId) {
      const rec = userTheorySavedLessons && userTheorySavedLessons[lessonId];
      if (!rec || typeof rec !== "object") {
        return { highlights: [], note: "" };
      }
      return {
        highlights: Array.isArray(rec.highlights) ? rec.highlights.slice() : [],
        note: typeof rec.note === "string" ? rec.note : ""
      };
    }

    function syncTheoryAccountBadge() {
      const badge = document.getElementById("theoryAccountBadge");
      if (badge) {
        badge.textContent = `Account: ${currentUsername || "username"}`;
      }
    }

    function syncHighlighterSwatchUI() {
      const dotBtn = document.getElementById("theoryColorDotBtn");
      if (dotBtn) {
        dotBtn.style.background = currentHighlighterColor;
      }
      document.querySelectorAll(".color-swatch-choice").forEach(btn => {
        btn.classList.toggle("active", btn.getAttribute("data-color") === currentHighlighterColor);
      });
    }

    function syncClearHighlightsButtonLabel() {
      const btn = document.getElementById("theoryClearHlBtn");
      if (!btn) return;
      btn.textContent = selectedHighlightIdsForClear.length > 0 ? "Clear Highlight" : "Clear Highlights";
    }

    function setTheorySaveStatus(msg = "") {
      const el = document.getElementById("theorySaveStatus");
      if (el) el.textContent = msg;
    }

    function populateTheorySelectors() {
      const catSelect = document.getElementById("theoryCategorySelect");
      const lessonSelect = document.getElementById("theoryLessonSelect");
      if (!catSelect || !lessonSelect) return;

      const catKeys = Object.keys(theoryCurriculum);
      if (!catKeys.includes(activeTheoryCategory)) {
        activeTheoryCategory = catKeys[0] || "pawn_structures";
      }

      catSelect.innerHTML = "";
      catKeys.forEach(key => {
        const opt = document.createElement("option");
        opt.value = key;
        opt.textContent = theoryCurriculum[key].title || key;
        if (key === activeTheoryCategory) opt.selected = true;
        catSelect.appendChild(opt);
      });

      const currentCat = theoryCurriculum[activeTheoryCategory];
      const lessons = (currentCat && currentCat.lessons) || [];
      if (!lessons.some(l => l.id === activeTheoryLessonId)) {
        activeTheoryLessonId = lessons.length ? lessons[0].id : "";
      }

      lessonSelect.innerHTML = "";
      lessons.forEach(lesson => {
        const opt = document.createElement("option");
        opt.value = lesson.id;
        opt.textContent = lesson.title;
        if (lesson.id === activeTheoryLessonId) opt.selected = true;
        lessonSelect.appendChild(opt);
      });
    }

    function parseStoredSanMovesList(storedMovesStr) {
      if (!storedMovesStr) return [];
      const cleaned = String(storedMovesStr)
        .replace(/\{[^}]*\}/g, " ")
        .replace(/\([^)]*\)/g, " ")
        .replace(/\d+\.(\.\.)?/g, " ")
        .replace(/\b(1-0|0-1|1\/2-1\/2|\*)\b/g, " ");
      return cleaned.trim().split(/\s+/).filter(Boolean);
    }

    async function loadTheoryLessonMovesOntoBoard(lesson) {
      if (!lesson) return;
      const movesList = parseStoredSanMovesList(lesson.stored_moves);
      if (!movesList.length) {
        showToastMessage("No stored moves in this lesson");
        return;
      }

      await postAction("/reset", {}, { keepAutoPlay: false });

      for (const sanToken of movesList) {
        const res = await fetch("/move", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ room: roomName(), move: sanToken })
        });
        if (!res.ok) break;
        const nextPayload = await res.json();
        if (!nextPayload || nextPayload.status !== "ok") break;
        state = nextPayload;
      }

      await postAction("/jump_start", {}, { keepAutoPlay: false });
      showToastMessage(`Loaded ${movesList.length} moves — use < > to step through`);
    }

    async function jumpTheoryBoardToMoveNumber(targetMoveNum) {
      const lesson = getCurrentLessonObject();
      if (!lesson) return;
      const movesList = parseStoredSanMovesList(lesson.stored_moves);
      const clampedStep = Math.max(0, Math.min(targetMoveNum, movesList.length));

      await postAction("/reset", {}, { keepAutoPlay: false });
      for (let i = 0; i < clampedStep; i++) {
        const res = await fetch("/move", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ room: roomName(), move: movesList[i] })
        });
        if (!res.ok) break;
        const nextPayload = await res.json();
        if (!nextPayload || nextPayload.status !== "ok") break;
        state = nextPayload;
      }
      render();
      showToastMessage(clampedStep === 0 ? "Start position" : `Board at move ${clampedStep} (${movesList[clampedStep - 1] || ""})`);
    }

    function toggleTheorySquareHighlight(sqName) {
      const normSq = String(sqName || "").toLowerCase();
      if (!/^[a-h][1-8]$/.test(normSq)) return;
      const idx = markedSquares.indexOf(normSq);
      if (idx >= 0) {
        markedSquares.splice(idx, 1);
      } else {
        markedSquares.push(normSq);
      }
      renderBoard();
      renderTheoryLessonView();
    }

    function buildFormattedParagraphHtml(paraText, paraIdx, paraHighlights) {
      const text = String(paraText || "");
      const cuts = new Set([0, text.length]);
      (paraHighlights || []).forEach(h => {
        const s = Math.max(0, Math.min(text.length, Number(h.start) || 0));
        const e = Math.max(s, Math.min(text.length, Number(h.end) || 0));
        if (e > s) {
          cuts.add(s);
          cuts.add(e);
        }
      });

      const sortedCuts = Array.from(cuts).sort((a, b) => a - b);
      let outHtml = "";

      for (let i = 0; i < sortedCuts.length - 1; i++) {
        const segStart = sortedCuts[i];
        const segEnd = sortedCuts[i + 1];
        if (segEnd <= segStart) continue;

        const segText = text.slice(segStart, segEnd);
        const covering = (paraHighlights || []).filter(h => {
          const s = Math.max(0, Math.min(text.length, Number(h.start) || 0));
          const e = Math.max(s, Math.min(text.length, Number(h.end) || 0));
          return s <= segStart && e >= segEnd;
        });

        const formattedSeg = linkifyChessTermsInSegment(segText);

        if (covering.length > 0) {
          const topHl = covering[covering.length - 1];
          const allIdsCsv = covering.map(c => c.id).join(",");
          const isSelectedForClear = covering.some(c => selectedHighlightIdsForClear.includes(c.id));
          const selClass = isSelectedForClear ? " selected-for-clear" : "";
          outHtml += `<mark class="theory-hl${selClass}" data-hl-ids="${escapeHtml(allIdsCsv)}" style="background:${escapeHtml(topHl.color)};">${formattedSeg}</mark>`;
        } else {
          outHtml += formattedSeg;
        }
      }

      return outHtml;
    }

    function linkifyChessTermsInSegment(segStr) {
      const tokenRegex = /(\b(?:[KQRBN][1-8]?[a-h]?x?[a-h][1-8](?:=[QRBN])?[+#]?|[a-h]x[a-h][1-8](?:=[QRBN])?[+#]?|[a-h][1-8](?:=[QRBN])?[+#]?|O-O-O|O-O)\b|\b(?:[a-h][1-8])-(?:[a-h][1-8])\b|\b[a-h][1-8]\b)/g;
      let result = "";
      let lastIndex = 0;
      let match;

      while ((match = tokenRegex.exec(segStr)) !== null) {
        const matchedText = match[0];
        const startIdx = match.index;
        if (startIdx > lastIndex) {
          result += escapeHtml(segStr.slice(lastIndex, startIdx));
        }

        const singleSqMatch = matchedText.match(/^([a-h][1-8])$/);
        const moveRangeMatch = matchedText.match(/^(?:[a-h][1-8])-([a-h][1-8])$/);

        if (singleSqMatch) {
          const sq = singleSqMatch[1].toLowerCase();
          const activeClass = markedSquares.includes(sq) ? " sq-active" : "";
          result += `<span class="theory-sq-link${activeClass}" data-sq="${escapeHtml(sq)}" title="Click to highlight square ${escapeHtml(sq)} on board">${escapeHtml(matchedText)}</span>`;
        } else if (moveRangeMatch) {
          const destSq = moveRangeMatch[1].toLowerCase();
          result += `<span class="theory-move-link" data-dest-sq="${escapeHtml(destSq)}" title="Click to highlight ${escapeHtml(destSq)} on board">${escapeHtml(matchedText)}</span>`;
        } else {
          result += `<span class="theory-move-link" data-san-move="${escapeHtml(matchedText)}" title="Click to play or step to ${escapeHtml(matchedText)}">${escapeHtml(matchedText)}</span>`;
        }

        lastIndex = startIdx + matchedText.length;
      }

      if (lastIndex < segStr.length) {
        result += escapeHtml(segStr.slice(lastIndex));
      }
      return result;
    }

    function renderTheoryLessonView() {
      populateTheorySelectors();
      syncTheoryAccountBadge();
      syncHighlighterSwatchUI();
      syncClearHighlightsButtonLabel();

      const container = document.getElementById("theoryTextContainer");
      const noteInput = document.getElementById("theoryNoteInput");
      if (!container) return;

      const lesson = getCurrentLessonObject();
      if (!lesson) {
        container.innerHTML = "<p>No theory lesson available.</p>";
        return;
      }

      const userRec = getCurrentUserLessonRecord(lesson.id);
      const highlights = userRec.highlights || [];
      const paragraphs = Array.isArray(lesson.paragraphs) ? lesson.paragraphs : [];

      let html = `<h3>${escapeHtml(lesson.title)}</h3>`;
      paragraphs.forEach((para, pIdx) => {
        const pHls = highlights.filter(h => Number(h.para_idx) === pIdx);
        html += `<p data-para-idx="${pIdx}">${buildFormattedParagraphHtml(para, pIdx, pHls)}</p>`;
      });

      container.innerHTML = html;

      if (noteInput && document.activeElement !== noteInput) {
        noteInput.value = userRec.note || "";
      }
    }

    function getOffsetsWithinParagraph(range, paraEl) {
      const fullText = paraEl.textContent || "";
      if (!fullText.length) return null;

      const preRange = document.createRange();
      preRange.selectNodeContents(paraEl);
      try {
        preRange.setEnd(range.startContainer, range.startOffset);
      } catch (e) {
        return null;
      }
      const start = preRange.toString().length;

      const selRange = document.createRange();
      selRange.selectNodeContents(paraEl);
      try {
        selRange.setEnd(range.endContainer, range.endOffset);
      } catch (e) {
        return null;
      }
      const end = selRange.toString().length;

      const cleanStart = Math.max(0, Math.min(fullText.length, start));
      const cleanEnd = Math.max(cleanStart, Math.min(fullText.length, end));
      if (cleanEnd <= cleanStart) return null;
      return { start: cleanStart, end: cleanEnd };
    }

    async function persistCurrentUserTheoryData(statusLabel = "Saved") {
      const lesson = getCurrentLessonObject();
      if (!lesson) return;

      const noteInput = document.getElementById("theoryNoteInput");
      const currentRec = getCurrentUserLessonRecord(lesson.id);
      const noteVal = noteInput ? noteInput.value : currentRec.note;

      userTheorySavedLessons[lesson.id] = {
        highlights: currentRec.highlights,
        note: noteVal
      };

      setTheorySaveStatus("Saving...");
      try {
        const res = await fetch("/save_theory_data", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            user: currentUsername || "username",
            lesson_id: lesson.id,
            highlights: currentRec.highlights,
            note: noteVal
          })
        });
        if (res.ok) {
          const data = await res.json();
          if (data && data.lessons && typeof data.lessons === "object") {
            userTheorySavedLessons = data.lessons;
          }
          setTheorySaveStatus(statusLabel);
        } else {
          setTheorySaveStatus("Save failed");
        }
      } catch (e) {
        setTheorySaveStatus("Offline / error");
      }
    }

    async function applyHighlightFromCurrentSelection() {
      const lesson = getCurrentLessonObject();
      if (!lesson) return;

      const sel = window.getSelection();
      if (!sel || sel.isCollapsed || sel.rangeCount === 0) {
        showTheoryPopup("Highlight not specified");
        return;
      }

      const container = document.getElementById("theoryTextContainer");
      const range = sel.getRangeAt(0);
      if (!container || !container.contains(range.commonAncestorContainer)) {
        showTheoryPopup("Highlight not specified");
        return;
      }

      const paraEls = Array.from(container.querySelectorAll("p[data-para-idx]"));
      const rec = getCurrentUserLessonRecord(lesson.id);
      let addedCount = 0;

      paraEls.forEach(pEl => {
        const pIdx = Number(pEl.getAttribute("data-para-idx"));
        const pRange = document.createRange();
        pRange.selectNodeContents(pEl);

        const startsAfterEnd = range.compareBoundaryPoints(Range.START_TO_END, pRange) <= 0;
        const endsBeforeStart = range.compareBoundaryPoints(Range.END_TO_START, pRange) >= 0;
        if (startsAfterEnd || endsBeforeStart) return;

        const clipped = range.cloneRange();
        if (clipped.compareBoundaryPoints(Range.START_TO_START, pRange) < 0) {
          clipped.setStart(pRange.startContainer, pRange.startOffset);
        }
        if (clipped.compareBoundaryPoints(Range.END_TO_END, pRange) > 0) {
          clipped.setEnd(pRange.endContainer, pRange.endOffset);
        }

        const offsets = getOffsetsWithinParagraph(clipped, pEl);
        if (offsets && offsets.end > offsets.start) {
          const hlId = `hl_${Date.now()}_${pIdx}_${offsets.start}_${offsets.end}_${Math.random().toString(36).slice(2, 6)}`;
          rec.highlights.push({
            id: hlId,
            para_idx: pIdx,
            start: offsets.start,
            end: offsets.end,
            color: currentHighlighterColor
          });
          addedCount += 1;
        }
      });

      if (addedCount === 0) {
        showTheoryPopup("Highlight not specified");
        return;
      }

      userTheorySavedLessons[lesson.id] = rec;
      selectedHighlightIdsForClear = [];
      sel.removeAllRanges();
      renderTheoryLessonView();
      await persistCurrentUserTheoryData("Highlight saved");
    }

    async function clearTheoryHighlights() {
      const lesson = getCurrentLessonObject();
      if (!lesson) return;
      const rec = getCurrentUserLessonRecord(lesson.id);
      if (!rec.highlights.length) {
        showToastMessage("No highlights to clear");
        return;
      }

      if (selectedHighlightIdsForClear.length > 0) {
        const removeSet = new Set(selectedHighlightIdsForClear);
        rec.highlights = rec.highlights.filter(h => !removeSet.has(h.id));
        selectedHighlightIdsForClear = [];
        userTheorySavedLessons[lesson.id] = rec;
        renderTheoryLessonView();
        await persistCurrentUserTheoryData("Highlight removed");
      } else {
        rec.highlights = [];
        selectedHighlightIdsForClear = [];
        userTheorySavedLessons[lesson.id] = rec;
        renderTheoryLessonView();
        await persistCurrentUserTheoryData("Highlights cleared");
      }
    }

    async function fetchTheoryCurriculumFromServer() {
      try {
        const res = await fetch("/theory_curriculum", { cache: "no-store" });
        if (res.ok) {
          const data = await res.json();
          if (data && data.curriculum && typeof data.curriculum === "object") {
            theoryCurriculum = data.curriculum;
            const catKeys = Object.keys(theoryCurriculum);
            if (catKeys.length) {
              activeTheoryCategory = catKeys[0];
              const firstLessons = theoryCurriculum[activeTheoryCategory].lessons || [];
              activeTheoryLessonId = firstLessons.length ? firstLessons[0].id : "";
            }
          }
        }
      } catch (e) {}
    }

    async function fetchUserTheoryDataFromServer() {
      try {
        const res = await fetch(`/theory_data?user=${encodeURIComponent(currentUsername || "username")}`, { cache: "no-store" });
        if (res.ok) {
          const data = await res.json();
          userTheorySavedLessons = (data && data.lessons && typeof data.lessons === "object") ? data.lessons : {};
        }
      } catch (e) {
        userTheorySavedLessons = {};
      }
    }

    function openAuthorPinModal() {
      const inp = document.getElementById("authorPinInput");
      if (inp) inp.value = "";
      document.getElementById("authorPinModal").classList.add("open");
      syncMenuClasses();
      setTimeout(() => { if (inp) inp.focus(); }, 30);
    }

    function closeAuthorPinModal() {
      document.getElementById("authorPinModal").classList.remove("open");
      syncMenuClasses();
    }

    function syncAuthorMetaPillsAndInputs() {
      const cat = theoryCurriculum[activeTheoryCategory];
      const lesson = getCurrentLessonObject();

      const topicTitleVal = authorDraftNewLesson
        ? (document.getElementById("authorTopicTitleInput").value || (cat ? cat.title : ""))
        : (cat ? cat.title : "");
      const lessonTitleVal = authorDraftNewLesson
        ? (document.getElementById("authorLessonTitleInput").value || "")
        : (lesson ? lesson.title : "");
      const movesVal = authorDraftNewLesson
        ? (document.getElementById("authorStoredMovesInput").value || "")
        : (lesson ? (lesson.stored_moves || "") : "");

      const pillTopicVal = document.getElementById("authorPillTopicVal");
      const pillLessonVal = document.getElementById("authorPillLessonVal");
      const pillMovesVal = document.getElementById("authorPillMovesVal");

      if (pillTopicVal) pillTopicVal.textContent = topicTitleVal || "(Untitled Topic)";
      if (pillLessonVal) pillLessonVal.textContent = lessonTitleVal || "(New Lesson Title)";
      if (pillMovesVal) pillMovesVal.textContent = movesVal ? movesVal : "(None)";

      document.querySelectorAll(".author-meta-pill").forEach(pill => {
        pill.classList.toggle("active-pill", pill.getAttribute("data-meta-field") === expandedAuthorMetaField);
      });

      document.getElementById("authorInlineTopicBox").classList.toggle("open", expandedAuthorMetaField === "topic");
      document.getElementById("authorInlineLessonBox").classList.toggle("open", expandedAuthorMetaField === "lesson");
      document.getElementById("authorInlineMovesBox").classList.toggle("open", expandedAuthorMetaField === "moves");
    }

    function toggleAuthorMetaEditor(fieldName) {
      expandedAuthorMetaField = (expandedAuthorMetaField === fieldName) ? null : fieldName;
      syncAuthorMetaPillsAndInputs();
      if (expandedAuthorMetaField === "topic") {
        document.getElementById("authorTopicTitleInput").focus();
      } else if (expandedAuthorMetaField === "lesson") {
        document.getElementById("authorLessonTitleInput").focus();
      } else if (expandedAuthorMetaField === "moves") {
        document.getElementById("authorStoredMovesInput").focus();
      }
    }

    function populateAuthorEditorForm(newLessonBlank = false) {
      authorDraftNewLesson = Boolean(newLessonBlank);
      expandedAuthorMetaField = null;
      const cat = theoryCurriculum[activeTheoryCategory];
      const lesson = getCurrentLessonObject();

      document.getElementById("authorTopicTitleInput").value = cat ? cat.title : "Pawn Structures";
      if (newLessonBlank) {
        document.getElementById("authorLessonTitleInput").value = "";
        document.getElementById("authorStoredMovesInput").value = "";
        document.getElementById("authorParagraphsInput").value = "";
      } else {
        document.getElementById("authorLessonTitleInput").value = lesson ? lesson.title : "";
        document.getElementById("authorStoredMovesInput").value = lesson ? (lesson.stored_moves || "") : "";
        document.getElementById("authorParagraphsInput").value = lesson && Array.isArray(lesson.paragraphs)
          ? lesson.paragraphs.join("\n\n")
          : "";
      }
      syncAuthorMetaPillsAndInputs();
    }

    function openAuthorEditorDrawer(newLessonBlank = false) {
      authorModeActive = true;
      const toggleBtn = document.getElementById("theoryAuthorToggleBtn");
      if (toggleBtn) {
        toggleBtn.textContent = "Author: ON";
        toggleBtn.classList.add("active-toggle");
      }
      populateAuthorEditorForm(newLessonBlank);
      document.getElementById("authorEditorDrawer").classList.add("open");
    }

    function closeAuthorEditorDrawer() {
      authorModeActive = false;
      authorFullscreen = false;
      expandedAuthorMetaField = null;
      const drawer = document.getElementById("authorEditorDrawer");
      if (drawer) {
        drawer.classList.remove("open");
        drawer.classList.remove("fullscreen-mode");
      }
      const expandBtn = document.getElementById("authorExpandBtn");
      if (expandBtn) expandBtn.textContent = "Expand";
      const toggleBtn = document.getElementById("theoryAuthorToggleBtn");
      if (toggleBtn) {
        toggleBtn.textContent = "Author Mode";
        toggleBtn.classList.remove("active-toggle");
      }
    }

    function toggleAuthorFullscreen() {
      authorFullscreen = !authorFullscreen;
      const drawer = document.getElementById("authorEditorDrawer");
      const expandBtn = document.getElementById("authorExpandBtn");
      if (drawer) {
        drawer.classList.toggle("fullscreen-mode", authorFullscreen);
      }
      if (expandBtn) {
        expandBtn.textContent = authorFullscreen ? "Restore" : "Expand";
      }
    }

    async function saveSharedCurriculumFromAuthor() {
      if (!authorVerifiedPin) {
        openAuthorPinModal();
        return;
      }

      const topicTitle = document.getElementById("authorTopicTitleInput").value.trim() || "Pawn Structures";
      const lessonTitle = document.getElementById("authorLessonTitleInput").value.trim();
      const storedMoves = document.getElementById("authorStoredMovesInput").value.trim();
      const rawParas = document.getElementById("authorParagraphsInput").value;

      if (!lessonTitle) {
        showToastMessage("Please enter a lesson title");
        return;
      }

      const paragraphs = rawParas
        .split(/\n\s*\n/)
        .map(p => p.trim())
        .filter(Boolean);
      if (!paragraphs.length) {
        const singleLines = rawParas.split("\n").map(p => p.trim()).filter(Boolean);
        paragraphs.push(...(singleLines.length ? singleLines : ["Lesson notes."]));
      }

      const nextCurr = JSON.parse(JSON.stringify(theoryCurriculum));
      if (!nextCurr[activeTheoryCategory]) {
        nextCurr[activeTheoryCategory] = { title: topicTitle, lessons: [] };
      }
      nextCurr[activeTheoryCategory].title = topicTitle;

      const lessonsArr = nextCurr[activeTheoryCategory].lessons;
      if (authorDraftNewLesson) {
        const baseSlug = lessonTitle.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "") || "lesson";
        let uniqueId = baseSlug;
        let counter = 2;
        while (lessonsArr.some(l => l.id === uniqueId)) {
          uniqueId = `${baseSlug}_${counter}`;
          counter += 1;
        }
        lessonsArr.push({
          id: uniqueId,
          title: lessonTitle,
          stored_moves: storedMoves,
          paragraphs
        });
        activeTheoryLessonId = uniqueId;
      } else {
        const idx = lessonsArr.findIndex(l => l.id === activeTheoryLessonId);
        if (idx >= 0) {
          lessonsArr[idx] = Object.assign({}, lessonsArr[idx], {
            title: lessonTitle,
            stored_moves: storedMoves,
            paragraphs
          });
        } else {
          const newId = lessonTitle.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "") || "lesson";
          lessonsArr.push({ id: newId, title: lessonTitle, stored_moves: storedMoves, paragraphs });
          activeTheoryLessonId = newId;
        }
      }

      setTheorySaveStatus("Publishing...");
      try {
        const res = await fetch("/save_theory_curriculum", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            pin: authorVerifiedPin,
            curriculum: nextCurr
          })
        });
        const data = await res.json();
        if (res.ok && data && data.curriculum) {
          theoryCurriculum = data.curriculum;
          authorDraftNewLesson = false;
          renderTheoryLessonView();
          syncAuthorMetaPillsAndInputs();
          setTheorySaveStatus("Shared curriculum saved");
          showToastMessage("Shared lesson saved for all users");
        } else {
          setTheorySaveStatus("Save failed");
          showToastMessage((data && data.message) || "Could not save curriculum");
        }
      } catch (e) {
        setTheorySaveStatus("Error");
        showToastMessage("Network error saving curriculum");
      }
    }

    async function deleteCurrentLessonFromAuthor() {
      if (!authorVerifiedPin) {
        openAuthorPinModal();
        return;
      }
      const nextCurr = JSON.parse(JSON.stringify(theoryCurriculum));
      const catObj = nextCurr[activeTheoryCategory];
      if (!catObj || !Array.isArray(catObj.lessons) || catObj.lessons.length <= 1) {
        showToastMessage("Keep at least one lesson in the topic");
        return;
      }
      catObj.lessons = catObj.lessons.filter(l => l.id !== activeTheoryLessonId);
      activeTheoryLessonId = catObj.lessons[0].id;

      try {
        const res = await fetch("/save_theory_curriculum", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ pin: authorVerifiedPin, curriculum: nextCurr })
        });
        const data = await res.json();
        if (res.ok && data && data.curriculum) {
          theoryCurriculum = data.curriculum;
          authorDraftNewLesson = false;
          renderTheoryLessonView();
          populateAuthorEditorForm(false);
          showToastMessage("Lesson deleted");
        }
      } catch (e) {
        showToastMessage("Could not delete lesson");
      }
    }

    async function enterTheoryMode() {
      stopAutoPlay();
      hasEnteredActivity = true;
      appScreenMode = "theory";
      lastActivityMode = "theory";
      menuOverlayOpen = false;
      gameResultInfo = null;
      gameOverModalOpen = false;
      rematchWaiting = false;
      rematchStatusMessage = "";
      setGameBanner("");
      markedSquares = [];
      clearGameOverDelayTimer();
      clearRematchTimer();
      document.getElementById("gameOverModal").classList.remove("open");
      syncMenuClasses();

      await fetchTheoryCurriculumFromServer();
      await fetchUserTheoryDataFromServer();
      renderTheoryLessonView();

      const currentLesson = getCurrentLessonObject();
      if (currentLesson && currentLesson.stored_moves) {
        await loadTheoryLessonMovesOntoBoard(currentLesson);
      }
    }

    function getGameResultMessage(resultCode, winnerSide, reasonText) {
      if (landingChosenOpponent === "human") {
        if (resultCode === "1/2-1/2") return "Game Drawn";
        return resultCode === "1-0" ? "White Wins" : "Black Wins";
      }
      if (resultCode === "1/2-1/2") return "Game Drawn";
      const mySide = landingChosenSide === "black" ? "b" : "w";
      if (winnerSide && winnerSide === mySide) return "You Won!";
      if (winnerSide && winnerSide !== mySide) return "You Lost";
      return reasonText || "Game Over";
    }

    function openGameOverModalNow() {
      if (!gameResultInfo) return;
      const titleEl = document.getElementById("gameOverTitle");
      const reasonEl = document.getElementById("gameOverReason");
      const statusEl = document.getElementById("rematchStatusText");
      const rematchBtn = document.getElementById("rematchBtn");
      const newGameBtn = document.getElementById("newGameBtn");

      titleEl.textContent = getGameResultMessage(gameResultInfo.result, gameResultInfo.winner, gameResultInfo.reason);
      reasonEl.textContent = `${gameResultInfo.reason} (${gameResultInfo.result})`;

      if (rematchWaiting) {
        statusEl.textContent = rematchStatusMessage || "Waiting for opponent to accept rematch...";
        rematchBtn.disabled = true;
        newGameBtn.disabled = true;
      } else {
        statusEl.textContent = rematchStatusMessage || "";
        rematchBtn.disabled = false;
        newGameBtn.disabled = false;
      }

      gameOverModalOpen = true;
      document.getElementById("gameOverModal").classList.add("open");
      syncMenuClasses();
    }

    function closeGameOverModalToBoard() {
      gameOverModalOpen = false;
      clearGameOverDelayTimer();
      document.getElementById("gameOverModal").classList.remove("open");
      syncMenuClasses();
    }

    function checkAutomaticGameOutcome(options = {}) {
      if (appScreenMode !== "game" || gameResultInfo) return false;
      const hasOutcome = Boolean(state.game_over || state.game_outcome);
      if (!hasOutcome) return false;

      stopAutoPlay();
      const resCode = (state.game_outcome && state.game_outcome.result) || state.result || "*";
      const reasonText = (state.game_outcome && state.game_outcome.reason) ||
        (state.in_check ? "Checkmate" : resCode === "1/2-1/2" ? "Draw" : "Game over");
      let winner = (state.game_outcome && state.game_outcome.winner) || null;
      if (!winner && (resCode === "1-0" || resCode === "0-1")) {
        winner = resCode === "1-0" ? "w" : "b";
      }

      gameResultInfo = {
        result: resCode,
        winner,
        reason: reasonText
      };
      rematchWaiting = false;
      rematchStatusMessage = "";
      setGameBanner(`${reasonText} (${resCode})`);
      renderBoard();
      syncMenuClasses();

      clearGameOverDelayTimer();
      if (options.showFinalMoveFirst) {
        gameOverDelayTimer = setTimeout(() => {
          gameOverDelayTimer = null;
          if (appScreenMode === "game" && gameResultInfo) {
            openGameOverModalNow();
          }
        }, 650);
      } else {
        openGameOverModalNow();
      }
      return true;
    }

    async function startFreshGameSession() {
      stopAutoPlay();
      clearGameOverDelayTimer();
      clearRematchTimer();
      gameResultInfo = null;
      gameOverModalOpen = false;
      rematchWaiting = false;
      rematchStatusMessage = "";
      lastSeenDeclinedSeq = 0;
      setGameBanner("");
      pendingPromotionMove = null;
      selectedSq = null;
      markedSquares = [];
      invalidSquareFlash = null;
      previewBoardOverride = null;
      document.getElementById("gameOverModal").classList.remove("open");
      document.getElementById("promotionModal").classList.remove("open");

      await postAction("/reset", {}, { keepAutoPlay: false });
      await sendGameAction("reset_game");

      flipped = landingAutoFlipBlack && landingChosenSide === "black";
      renderBoard();
      renderEval();

      if (landingChosenOpponent === "bot" && landingChosenSide === "black" && state.turn === "w") {
        await new Promise((r) => setTimeout(r, 1000));
        await postAction("/stockfish_move", {}, { keepAutoPlay: false });
        checkAutomaticGameOutcome({ showFinalMoveFirst: false });
      }
    }

    async function enterGameMode(sideStr, opponentStr, options = {}) {
      const keepExistingMoves = Boolean(options.keepExistingMoves);
      landingChosenSide = sideStr === "black" ? "black" : "white";
      landingChosenOpponent = opponentStr === "human" ? "human" : "bot";

      hasEnteredActivity = true;
      appScreenMode = "game";
      lastActivityMode = "game";
      menuOverlayOpen = false;
      closeAuthorEditorDrawer();
      syncMenuClasses();

      if (!keepExistingMoves) {
        await startFreshGameSession();
      } else {
        flipped = landingAutoFlipBlack && landingChosenSide === "black";
        renderBoard();
        renderEval();
        syncServerGameState(state, { showFinalMoveFirst: false });
        checkAutomaticGameOutcome({ showFinalMoveFirst: false });
      }
    }

    function enterAnalysisMode() {
      stopAutoPlay();
      clearGameOverDelayTimer();
      clearRematchTimer();
      gameResultInfo = null;
      gameOverModalOpen = false;
      rematchWaiting = false;
      rematchStatusMessage = "";
      setGameBanner("");
      markedSquares = [];
      document.getElementById("gameOverModal").classList.remove("open");

      hasEnteredActivity = true;
      appScreenMode = "analysis";
      lastActivityMode = "analysis";
      menuOverlayOpen = false;
      syncMenuClasses();
      render({ bringTreeIntoView: true });
    }

    function showLandingStep(step) {
      document.getElementById("landStepMain").style.display = step === "main" ? "block" : "none";
      document.getElementById("landStepSide").style.display = step === "side" ? "block" : "none";
      document.getElementById("landStepOpponent").style.display = step === "opponent" ? "block" : "none";
      document.getElementById("landStepTrain").style.display = step === "train" ? "block" : "none";
      document.getElementById("landStepSettings").style.display = step === "settings" ? "block" : "none";
    }

    function updateLandingGreeting(name) {
      const clean = (name || "").trim() || "username";
      const el = document.getElementById("landingGreetingText");
      if (el) {
        el.textContent = `Welcome, ${clean} — what would you like to do?`;
      }
    }

    function openLandingSettings() {
      const accDisp = document.getElementById("landAccountNameDisplay");
      if (accDisp) accDisp.textContent = currentUsername || "username";
      const panelsCheckbox = document.getElementById("landPanelsToggle");
      if (panelsCheckbox) panelsCheckbox.checked = !panelsHidden;
      document.getElementById("landEvalToggle").checked = document.querySelector(".eval-wrap").style.display !== "none";
      document.getElementById("landAutoFlipBlack").checked = landingAutoFlipBlack;
      document.getElementById("landHintsToggle").checked = hintsEnabled();
      document.getElementById("landSoundToggle").checked = soundEnabled();
      showLandingStep("settings");
    }

    function saveLandingSettings() {
      updateLandingGreeting(currentUsername);
      syncTheoryAccountBadge();

      const panelsCheckbox = document.getElementById("landPanelsToggle");
      if (panelsCheckbox) {
        panelsHidden = !panelsCheckbox.checked;
        syncPanelsVisibilityUI();
      }

      const showEval = document.getElementById("landEvalToggle").checked;
      document.querySelector(".eval-wrap").style.display = showEval ? "" : "none";
      landingAutoFlipBlack = document.getElementById("landAutoFlipBlack").checked;
      try { localStorage.setItem("cw_hints", document.getElementById("landHintsToggle").checked ? "1" : "0"); } catch (e) {}
      clearHintDots();
      try { localStorage.setItem("cw_sound", document.getElementById("landSoundToggle").checked ? "1" : "0"); } catch (e) {}
      if (soundEnabled()) playSound("move");

      if (appScreenMode === "theory") {
        fetchUserTheoryDataFromServer().then(() => renderTheoryLessonView());
      }
    }

    function getActiveBoardMap() {
      return previewBoardOverride || state.board || {};
    }

    function isWhitePieceSymbol(sym) {
      return Boolean(sym) && sym === sym.toUpperCase();
    }

    function isPieceOwnedByCurrentTurn(sym) {
      if (!sym) return false;
      const isW = isWhitePieceSymbol(sym);
      return (state.turn === "w" && isW) || (state.turn === "b" && !isW);
    }

    function isPawnPromotionMove(fromSq, toSq) {
      const board = getActiveBoardMap();
      const piece = board[fromSq];
      if (!piece || piece.toLowerCase() !== "p") return false;
      const destRank = toSq[1];
      if (piece === "P" && destRank === "8") return true;
      if (piece === "p" && destRank === "1") return true;
      return false;
    }

    function openPromotionModal(fromSq, toSq) {
      const board = getActiveBoardMap();
      const piece = board[fromSq];
      const isWhite = piece ? isWhitePieceSymbol(piece) : (state.turn === "w");
      pendingPromotionMove = { fromSq, toSq, isWhite };

      document.getElementById("promoGlyphQ").textContent = isWhite ? GLYPHS.Q : GLYPHS.q;
      document.getElementById("promoGlyphR").textContent = isWhite ? GLYPHS.R : GLYPHS.r;
      document.getElementById("promoGlyphB").textContent = isWhite ? GLYPHS.B : GLYPHS.b;
      document.getElementById("promoGlyphN").textContent = isWhite ? GLYPHS.N : GLYPHS.n;

      document.getElementById("promotionModal").classList.add("open");
      syncMenuClasses();
    }

    function closePromotionModal() {
      pendingPromotionMove = null;
      document.getElementById("promotionModal").classList.remove("open");
      syncMenuClasses();
    }

    function triggerInvalidSquareFeedback(sqName) {
      if (!sqName) return;
      playSound("illegal");
      invalidSquareFlash = sqName;
      renderBoard();
      setTimeout(() => {
        if (invalidSquareFlash === sqName) {
          invalidSquareFlash = null;
          renderBoard();
        }
      }, 450);
    }

    function animateRevertPiece(fromSq, toSq, pieceSymbol, onDone) {
      const boardEl = document.getElementById("board");
      const fromEl = boardEl ? boardEl.querySelector(`.sq[data-sq="${fromSq}"]`) : null;
      const toEl = boardEl ? boardEl.querySelector(`.sq[data-sq="${toSq}"]`) : null;

      if (!fromEl || !toEl || !pieceSymbol) {
        if (onDone) onDone();
        return;
      }

      const rFrom = fromEl.getBoundingClientRect();
      const rTo = toEl.getBoundingClientRect();

      const ghost = document.createElement("div");
      ghost.textContent = GLYPHS[pieceSymbol] || pieceSymbol;
      ghost.style.position = "fixed";
      ghost.style.left = `${rTo.left}px`;
      ghost.style.top = `${rTo.top}px`;
      ghost.style.width = `${rTo.width}px`;
      ghost.style.height = `${rTo.height}px`;
      ghost.style.display = "flex";
      ghost.style.alignItems = "center";
      ghost.style.justifyContent = "center";
      ghost.style.fontSize = getComputedStyle(toEl).fontSize;
      ghost.style.color = "#181818";
      ghost.style.zIndex = "180";
      ghost.style.pointerEvents = "none";
      ghost.style.transition = "transform 220ms ease-out";
      document.body.appendChild(ghost);

      requestAnimationFrame(() => {
        ghost.style.transform = `translate(${rFrom.left - rTo.left}px, ${rFrom.top - rTo.top}px)`;
      });

      setTimeout(() => {
        ghost.remove();
        if (onDone) onDone();
      }, 235);
    }

    async function postAction(url, body = {}, opts = {}) {
      if (!opts.keepAutoPlay) {
        stopAutoPlay();
      }
      requestInFlight = true;
      try {
        const res = await fetch(url, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(Object.assign({ room: roomName(), flipped: Boolean(flipped) }, body))
        });
        if (res.status === 401) {
          await handleLogout();
          return null;
        }
        const data = await res.json();
        state = data;
        if ((url === "/load_repertoire" || url === "/select_pgn_game") && data.status !== "error" && Array.isArray(data.pgn_games)) {
          const gi = typeof data.current_game_index === "number" ? data.current_game_index : 0;
          const og = data.pgn_games[gi];
          if (og) {
            if (typeof og.flipped === "boolean") {
              flipped = og.flipped;
            } else if (data.active_repertoire && data.active_repertoire.side === "black") {
              flipped = true;
            } else if (data.active_repertoire && data.active_repertoire.side === "white") {
              flipped = false;
            }
          }
        }
        if (typeof state.pgn === "string") {
          lastExportedPgn = state.pgn;
        }
        selectedSq = null;
        editingNote = false;
        render(opts);
        syncServerGameState(state, { showFinalMoveFirst: false });
        return data;
      } finally {
        requestInFlight = false;
      }
    }

    async function finalizeMove(moveUci, opts = {}) {
      if (isModalBlockingInteraction() || gameResultInfo || state.game_over || state.game_outcome) return;

      if (appScreenMode === "game") {
        const expectedTurn = landingChosenSide === "black" ? "b" : "w";
        if (state.turn && state.turn !== expectedTurn) {
          return;
        }
      }

      if (!isFreeEditEnabled() && Array.isArray(state.legal_moves) && state.legal_moves.length) {
        const isLegal = state.legal_moves.some((m) => m === moveUci || (moveUci.length === 4 && m.slice(0, 4) === moveUci));
        if (!isLegal) {
          selectedSq = null;
          triggerInvalidSquareFeedback(moveUci.slice(2, 4));
          return;
        }
      }

      const useRepertoirePractice = appScreenMode !== "game" && hasLoadedRepertoireMaterial() && !isFreeEditEnabled();

      if (useRepertoirePractice) {
        const boardBefore = Object.assign({}, getActiveBoardMap());
        const fromSq = moveUci.slice(0, 2);
        const toSq = moveUci.slice(2, 4);
        const movedPieceSym = boardBefore[fromSq];

        const optimisticBoard = Object.assign({}, boardBefore);
        if (movedPieceSym) {
          delete optimisticBoard[fromSq];
          optimisticBoard[toSq] = movedPieceSym;
        }
        previewBoardOverride = optimisticBoard;
        selectedSq = null;
        renderBoard();

        const moveShownAt = Date.now();
        requestInFlight = true;
        let payload = null;
        try {
          const res = await fetch("/repertoire_move", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              room: roomName(),
              move: moveUci,
              auto_reply: autoRepertoireResponse
            })
          });
          if (res.status === 401) {
            await handleLogout();
            return;
          }
          payload = await res.json();
        } finally {
          requestInFlight = false;
        }

        if (payload && payload.repertoire_ok) {
          if (payload.reply_san) {  // the computer's reply appears 1 second after your move, so it feels natural
            const left = 1000 - (Date.now() - moveShownAt);
            if (left > 0) {
              revertingInvalidMove = true;
              await new Promise((r) => setTimeout(r, left));
              revertingInvalidMove = false;
            }
          }
          previewBoardOverride = null;
          state = payload;
          if (typeof state.pgn === "string") {
            lastExportedPgn = state.pgn;
          }
          editingNote = false;
          render({ bringTreeIntoView: true, scrollMoveTree: true });
          if (payload.message) {
            showToastMessage(payload.message);
          }
          if (voiceModeActive && !opts.fromVoice && payload.reply_spoken) {
            speakComputerReply(payload.reply_spoken, payload.reply_san || "");
          }
          return;
        }

        if (payload && payload.status === "out_of_repertoire") {
          revertingInvalidMove = true;
          invalidSquareFlash = toSq;
          renderBoard();

          animateRevertPiece(fromSq, toSq, movedPieceSym, () => {
            soundSkipNext = true;
            previewBoardOverride = null;
            invalidSquareFlash = null;
            revertingInvalidMove = false;
            renderBoard();
            showToastMessage(payload.message || "Not in repertoire");
          });
          return;
        }

        previewBoardOverride = null;
        if (payload) {
          state = payload;
          render({ scrollMoveTree: true });
        }
        triggerInvalidSquareFeedback(toSq);
        return;
      }

      const data = await postAction("/move", { move: moveUci }, { bringTreeIntoView: true, scrollMoveTree: true });
      if (!data || data.status !== "ok") {
        triggerInvalidSquareFeedback(moveUci.slice(2, 4));
        return;
      }

      if (appScreenMode === "game") {
        const endedAfterPlayerMove = checkAutomaticGameOutcome({ showFinalMoveFirst: true });
        if (!endedAfterPlayerMove && landingChosenOpponent === "bot" && !state.game_over) {
          await new Promise((r) => setTimeout(r, 1000));  // the bot "thinks" for a second
          if (appScreenMode !== "game" || state.game_over || state.game_outcome ||
              state.turn === (landingChosenSide === "black" ? "b" : "w")) return;  // game changed while waiting
          await postAction("/stockfish_move", {}, { bringTreeIntoView: true, scrollMoveTree: true });
          checkAutomaticGameOutcome({ showFinalMoveFirst: true });
        }
      }
    }

    let soundPrevBoard = null, soundSkipNext = false;
    function renderBoard() {
      const boardEl = document.getElementById("board");
      boardEl.innerHTML = "";

      const board = getActiveBoardMap();
      {
        const keys = Object.keys(board);
        if (soundPrevBoard && !soundSkipNext) {
          let diff = 0;
          new Set([...keys, ...Object.keys(soundPrevBoard)]).forEach((k) => { if (board[k] !== soundPrevBoard[k]) diff++; });
          if (diff >= 1 && diff <= 4) playSound(keys.length < Object.keys(soundPrevBoard).length ? "capture" : "move");
        }
        soundSkipNext = false;
        soundPrevBoard = Object.assign({}, board);
      }
      const lastMove = previewBoardOverride ? [] : (state.last_move || []);
      const ranks = flipped ? [...RANKS].reverse() : RANKS;
      const files = flipped ? [...FILES].reverse() : FILES;

      const bottomRank = ranks[ranks.length - 1];
      const leftFile = files[0];

      const activeOutcome = gameResultInfo || state.game_outcome || null;

      ranks.forEach((r, rIdx) => {
        files.forEach((f, fIdx) => {
          const sq = `${f}${r}`;
          const isLight = (rIdx + fIdx) % 2 === 0;
          const el = document.createElement("div");
          el.className = `sq ${isLight ? "light" : "dark"}`;
          el.dataset.sq = sq;

          if (lastMove.includes(sq)) el.classList.add("last-move");
          if (markedSquares.includes(sq)) el.classList.add("marked-sq");
          if (invalidSquareFlash === sq) el.classList.add("invalid-sq");
          if (selectedSq === sq) el.classList.add("selected");

          if (r === bottomRank) {
            const fileCoord = document.createElement("span");
            fileCoord.className = "coord-bottom";
            fileCoord.textContent = f;
            el.appendChild(fileCoord);
          }
          if (f === leftFile) {
            const rankCoord = document.createElement("span");
            rankCoord.className = "coord-left";
            rankCoord.textContent = r;
            el.appendChild(rankCoord);
          }

          const sym = board[sq];
          if (sym) {
            const pieceSpan = document.createElement("span");
            pieceSpan.className = "piece";
            pieceSpan.textContent = GLYPHS[sym] || sym;
            el.appendChild(pieceSpan);

            if (activeOutcome && (sym === "K" || sym === "k")) {
              const pieceSide = sym === "K" ? "w" : "b";
              if (activeOutcome.winner === "w" || activeOutcome.winner === "b") {
                const badge = document.createElement("span");
                if (activeOutcome.winner === pieceSide) {
                  badge.className = "king-outcome-badge win";
                  badge.textContent = "\u2713";
                  badge.title = "Winner";
                } else {
                  badge.className = "king-outcome-badge loss";
                  badge.textContent = "\u2715";
                  badge.title = "Defeated";
                }
                el.appendChild(badge);
              }
            }
          }

          el.onclick = async () => {
            if (isModalBlockingInteraction() || revertingInvalidMove || gameResultInfo || state.game_over || state.game_outcome) return;

            if (appScreenMode === "game") {
              const expectedTurn = landingChosenSide === "black" ? "b" : "w";
              if (state.turn && state.turn !== expectedTurn) {
                return;
              }
            }

            if (!selectedSq) {
              if (sym && isPieceOwnedByCurrentTurn(sym)) {
                selectedSq = sq;
                renderBoard();
              } else if (sym) {
                triggerInvalidSquareFeedback(sq);
              }
              return;
            }

            if (selectedSq === sq) {
              selectedSq = null;
              renderBoard();
              return;
            }

            if (sym && isPieceOwnedByCurrentTurn(sym)) {
              selectedSq = sq;
              renderBoard();
              return;
            }

            const fromSq = selectedSq;
            if (isPawnPromotionMove(fromSq, sq)) {
              const candidateUci = `${fromSq}${sq}q`;
              const legal = state.legal_moves || [];
              if (!legal.includes(candidateUci)) {
                triggerInvalidSquareFeedback(sq);
                selectedSq = null;
                renderBoard();
                return;
              }
              selectedSq = null;
              renderBoard();
              openPromotionModal(fromSq, sq);
              return;
            }

            await finalizeMove(`${fromSq}${sq}`);
          };

          boardEl.appendChild(el);
        });
      });
      if (selectedSq) showHintDots(legalDestsFrom(selectedSq));
    }

    // ---- sounds (made in the browser; switched on in Settings, remembered on this device) ----
    let _cwAc = null, _cwNoise = null;
    function soundEnabled() { try { return localStorage.getItem("cw_sound") === "1"; } catch (e) { return false; } }
    function cwAudio() {
      try {
        if (!_cwAc) { const C = window.AudioContext || window.webkitAudioContext; if (!C) return null; _cwAc = new C(); }
        if (_cwAc.state === "suspended") _cwAc.resume();
        return _cwAc;
      } catch (e) { return null; }
    }
    function cwNoise(ac) {
      if (_cwNoise) return _cwNoise;
      const n = Math.floor(ac.sampleRate * 0.08), b = ac.createBuffer(1, n, ac.sampleRate), d = b.getChannelData(0);
      for (let k = 0; k < n; k++) d[k] = Math.random() * 2 - 1;
      return (_cwNoise = b);
    }
    function cwKnock(ac, t, o) {
      const out = ac.createGain(); out.gain.value = o.vol; out.connect(ac.destination);
      [[1, 1, o.decay], [o.ratio, o.partial, o.decay * 0.55]].forEach(([r, amp, dec]) => {   // two wood resonances
        const osc = ac.createOscillator(), og = ac.createGain();
        osc.type = "sine"; osc.frequency.setValueAtTime(o.freq * r, t); osc.frequency.exponentialRampToValueAtTime(o.freq * r * 0.72, t + dec);
        og.gain.setValueAtTime(amp, t); og.gain.exponentialRampToValueAtTime(0.001, t + dec);
        osc.connect(og); og.connect(out); osc.start(t); osc.stop(t + dec + 0.02);
      });
      const src = ac.createBufferSource(), bp = ac.createBiquadFilter(), ng = ac.createGain();   // the short "tap" of wood on wood
      src.buffer = cwNoise(ac); bp.type = "bandpass"; bp.frequency.value = o.click; bp.Q.value = 0.8;
      ng.gain.setValueAtTime(o.clickVol, t); ng.gain.exponentialRampToValueAtTime(0.001, t + o.clickDecay);
      src.connect(bp); bp.connect(ng); ng.connect(out); src.start(t); src.stop(t + o.clickDecay + 0.02);
    }
    function playSound(kind) {
      if (!soundEnabled()) return;
      const ac = cwAudio(); if (!ac) return;
      const t = ac.currentTime + 0.005;
      if (kind === "move") cwKnock(ac, t, { vol: 1.0, freq: 260, ratio: 2.4, partial: 0.32, decay: 0.07, click: 1100, clickVol: 0.6, clickDecay: 0.02 });
      else if (kind === "capture") cwKnock(ac, t, { vol: 1.25, freq: 165, ratio: 2.2, partial: 0.45, decay: 0.13, click: 800, clickVol: 1.1, clickDecay: 0.035 });
      else if (kind === "illegal" || kind === "fail") {
        const o = ac.createOscillator(), f = ac.createBiquadFilter(), g = ac.createGain();
        const fail = kind === "fail", dur = fail ? 0.5 : 0.2;
        o.type = fail ? "triangle" : "square";
        o.frequency.setValueAtTime(fail ? 330 : 120, t); o.frequency.exponentialRampToValueAtTime(fail ? 150 : 90, t + dur);
        f.type = "lowpass"; f.frequency.value = fail ? 900 : 500;
        g.gain.setValueAtTime(fail ? 0.28 : 0.16, t); g.gain.exponentialRampToValueAtTime(0.001, t + dur);
        o.connect(f); f.connect(g); g.connect(ac.destination); o.start(t); o.stop(t + dur + 0.02);
      }
    }
    document.addEventListener("pointerdown", () => { if (soundEnabled()) cwAudio(); }, { passive: true });

    // ---- legal-move dots (switched on in Settings, remembered on this device) ----
    function hintsEnabled() { try { return localStorage.getItem("cw_hints") === "1"; } catch (e) { return false; } }
    function clearHintDots() { document.querySelectorAll("#board .hintdot").forEach((n) => n.remove()); }
    function showHintDots(dests) {
      clearHintDots();
      if (!hintsEnabled() || !dests) return;
      dests.forEach((to) => {
        const el = document.querySelector('#board .sq[data-sq="' + to + '"]');
        if (!el) return;
        const d = document.createElement("span");
        d.className = "hintdot" + (el.querySelector(".piece") ? " occ" : "");
        el.appendChild(d);
      });
    }
    function legalDestsFrom(sq) {
      return (state.legal_moves || []).filter((m) => m.slice(0, 2) === sq).map((m) => m.slice(2, 4));
    }

    // ---- drag and drop (touch and mouse); click-then-click still works ----
    function enableBoardDrag(boardEl, pieceSelector, canStart, onDrop, onDragStart, onDragEnd) {
      if (!boardEl) return;
      boardEl.style.touchAction = "none";
      boardEl.style.userSelect = "none";
      boardEl.style.webkitUserSelect = "none";
      let st = null, ghost = null, suppress = false;
      const cleanup = () => {
        if (ghost) { ghost.remove(); ghost = null; }
        if (st && st.pieceEl) st.pieceEl.style.opacity = "";
        if (st && st.drag) { try { boardEl.releasePointerCapture(st.id); } catch (e) {} if (onDragEnd) onDragEnd(); }
        st = null;
      };
      const moveGhost = (e) => {
        if (!ghost) return;
        ghost.style.left = (e.clientX - ghost.offsetWidth / 2) + "px";
        ghost.style.top = (e.clientY - ghost.offsetHeight / 2) + "px";
      };
      boardEl.addEventListener("dragstart", (e) => e.preventDefault());
      boardEl.addEventListener("click", (e) => {
        if (suppress) { e.stopPropagation(); e.preventDefault(); suppress = false; }
      }, true);
      boardEl.addEventListener("pointerdown", (e) => {
        if (st) cleanup();
        if (e.pointerType === "mouse" && e.button !== 0) return;
        const sqEl = e.target.closest && e.target.closest(".sq");
        if (!sqEl || !boardEl.contains(sqEl)) return;
        const pieceEl = sqEl.querySelector(pieceSelector);
        const sq = sqEl.dataset.sq;
        if (!pieceEl || !sq || !canStart(sq)) return;
        st = { sq, sqEl, pieceEl, id: e.pointerId, x: e.clientX, y: e.clientY, drag: false };
      });
      boardEl.addEventListener("pointermove", (e) => {
        if (!st || e.pointerId !== st.id) return;
        if (!st.drag) {
          if (Math.hypot(e.clientX - st.x, e.clientY - st.y) < 6) return;
          st.drag = true;
          const cs = getComputedStyle(st.pieceEl), r = st.sqEl.getBoundingClientRect();
          ghost = document.createElement("div");
          ghost.textContent = st.pieceEl.textContent;
          Object.assign(ghost.style, {
            position: "fixed", left: "0px", top: "0px", width: (r.width * 1.25) + "px", height: (r.height * 1.25) + "px",
            display: "flex", alignItems: "center", justifyContent: "center", pointerEvents: "none", zIndex: "99999",
            fontSize: (parseFloat(cs.fontSize) * 1.25) + "px", fontFamily: cs.fontFamily, fontWeight: cs.fontWeight,
            color: cs.color, textShadow: cs.textShadow, lineHeight: "1", webkitTextStroke: cs.webkitTextStroke
          });
          document.body.appendChild(ghost);
          st.pieceEl.style.opacity = "0.3";
          if (onDragStart) onDragStart(st.sq);
          try { boardEl.setPointerCapture(st.id); } catch (err) {}
        }
        e.preventDefault();
        moveGhost(e);
      });
      boardEl.addEventListener("pointerup", (e) => {
        if (!st || e.pointerId !== st.id) return;
        if (!st.drag) { st = null; return; }
        const from = st.sq;
        if (ghost) ghost.style.display = "none";
        const under = document.elementFromPoint(e.clientX, e.clientY);
        const toEl = under && under.closest ? under.closest(".sq") : null;
        const to = toEl && boardEl.contains(toEl) ? toEl.dataset.sq : null;
        cleanup();
        suppress = true;
        setTimeout(() => { suppress = false; }, 80);
        if (to && to !== from) onDrop(from, to);
      });
      boardEl.addEventListener("pointercancel", () => { cleanup(); });
    }

    enableBoardDrag(document.getElementById("board"), ".piece",
      (sq) => {
        if (isModalBlockingInteraction() || revertingInvalidMove || gameResultInfo || state.game_over || state.game_outcome) return false;
        if (appScreenMode === "game") {
          const expectedTurn = landingChosenSide === "black" ? "b" : "w";
          if (state.turn && state.turn !== expectedTurn) return false;
        }
        const sym = getActiveBoardMap()[sq];
        return !!(sym && isPieceOwnedByCurrentTurn(sym));
      },
      async (fromSq, toSq) => {
        if (isModalBlockingInteraction() || revertingInvalidMove || gameResultInfo || state.game_over || state.game_outcome) return;
        selectedSq = null;
        if (isPawnPromotionMove(fromSq, toSq)) {
          const legal = state.legal_moves || [];
          if (!legal.includes(`${fromSq}${toSq}q`)) {
            triggerInvalidSquareFeedback(toSq);
            renderBoard();
            return;
          }
          renderBoard();
          openPromotionModal(fromSq, toSq);
          return;
        }
        await finalizeMove(`${fromSq}${toSq}`);
      },
      (sq) => showHintDots(legalDestsFrom(sq)),
      () => clearHintDots());

    function renderEval() {
      const ev = state.eval || { label: "0.0", white_pct: 50 };
      const pct = Math.max(3, Math.min(97, Number(ev.white_pct ?? 50)));
      const evalBar = document.querySelector(".eval-bar");
      if (evalBar) {
        evalBar.classList.toggle("flipped", Boolean(flipped));
      }
      document.getElementById("evalWhite").style.height = `${pct}%`;
      document.getElementById("evalLabel").textContent = ev.label || "0.0";
    }

    function createMoveNodeSpan(node) {
      const span = document.createElement("span");
      span.className = "move-item";
      span.dataset.nodeId = node.id;
      if (node.id === state.node_id) span.classList.add("active");
      if (node.note && node.note.trim()) span.classList.add("has-note");
      span.textContent = node.san;
      span.title = node.explanation || node.san;
      span.onclick = async (e) => {
        e.stopPropagation();
        await postAction("/jump_node", { node_id: node.id }, { bringTreeIntoView: false });
      };
      return span;
    }

    function renderBranchBlock(branchObj, depthLabel = "Branch") {
      const frame = document.createElement("div");
      frame.className = "branch-frame";

      const nodes = (branchObj && branchObj.nodes) || [];
      if (!nodes.length) return frame;

      const header = document.createElement("div");
      header.className = "branch-header";

      const firstNode = nodes[0];
      const prefix = firstNode.color === "w" ? `${firstNode.move_num}.` : `${firstNode.move_num}...`;
      const titleSpan = document.createElement("span");
      titleSpan.textContent = `${depthLabel} from ${prefix} ${firstNode.san}`;
      header.appendChild(titleSpan);

      if (firstNode.parent_id) {
        const promoBtn = document.createElement("button");
        promoBtn.type = "button";
        promoBtn.className = "mini";
        promoBtn.textContent = "Promote";
        promoBtn.title = "Make this branch the main continuation here";
        promoBtn.onclick = async (e) => {
          e.stopPropagation();
          await postAction("/promote_branch", { node_id: firstNode.id }, { bringTreeIntoView: true });
        };
        header.appendChild(promoBtn);
      }

      frame.appendChild(header);

      const movesRow = document.createElement("div");
      movesRow.className = "branch-moves";

      let i = 0;
      while (i < nodes.length) {
        const cur = nodes[i];
        if (cur.color === "w") {
          const pair = document.createElement("span");
          pair.className = "move-pair";

          const numSpan = document.createElement("span");
          numSpan.className = "move-num";
          numSpan.textContent = `${cur.move_num}.`;
          pair.appendChild(numSpan);
          pair.appendChild(createMoveNodeSpan(cur));

          if (i + 1 < nodes.length && nodes[i + 1].color === "b") {
            pair.appendChild(createMoveNodeSpan(nodes[i + 1]));
            i += 2;
          } else {
            i += 1;
          }
          movesRow.appendChild(pair);
        } else {
          const pair = document.createElement("span");
          pair.className = "move-pair";

          const numSpan = document.createElement("span");
          numSpan.className = "move-num";
          numSpan.textContent = `${cur.move_num}...`;
          pair.appendChild(numSpan);
          pair.appendChild(createMoveNodeSpan(cur));
          movesRow.appendChild(pair);
          i += 1;
        }
      }

      frame.appendChild(movesRow);

      nodes.forEach(n => {
        if (n.branches && n.branches.length) {
          n.branches.forEach((subBranch, idx) => {
            const subLabel = n.branches.length > 1 ? `Sub-branch ${idx + 1}` : "Sub-branch";
            frame.appendChild(renderBranchBlock(subBranch, subLabel));
          });
        }
      });

      return frame;
    }

    function renderMoves(opts = {}) {
      const wrap = document.getElementById("movesWrap");
      const prevScrollTop = wrap.scrollTop;
      wrap.innerHTML = "";

      const treeStruct = state.tree_structured || {};
      const mainLine = treeStruct.main_line || { nodes: [] };
      const rootBranches = treeStruct.root_branches || [];
      const mainNodes = mainLine.nodes || [];

      const mainPairsContainer = document.createElement("div");
      mainPairsContainer.className = "main-pairs";

      let i = 0;
      while (i < mainNodes.length) {
        const cur = mainNodes[i];
        if (cur.color === "w") {
          const pair = document.createElement("span");
          pair.className = "move-pair";

          const numSpan = document.createElement("span");
          numSpan.className = "move-num";
          numSpan.textContent = `${cur.move_num}.`;
          pair.appendChild(numSpan);
          pair.appendChild(createMoveNodeSpan(cur));

          if (i + 1 < mainNodes.length && mainNodes[i + 1].color === "b") {
            pair.appendChild(createMoveNodeSpan(mainNodes[i + 1]));
            i += 2;
          } else {
            i += 1;
          }
          mainPairsContainer.appendChild(pair);
        } else {
          const pair = document.createElement("span");
          pair.className = "move-pair";

          const numSpan = document.createElement("span");
          numSpan.className = "move-num";
          numSpan.textContent = `${cur.move_num}...`;
          pair.appendChild(numSpan);
          pair.appendChild(createMoveNodeSpan(cur));
          mainPairsContainer.appendChild(pair);
          i += 1;
        }
      }

      if (mainPairsContainer.childNodes.length > 0) {
        wrap.appendChild(mainPairsContainer);
      }

      mainNodes.forEach(n => {
        if (n.branches && n.branches.length) {
          n.branches.forEach((br, idx) => {
            const label = n.branches.length > 1 ? `Branch ${idx + 1}` : "Branch";
            wrap.appendChild(renderBranchBlock(br, label));
          });
        }
      });

      rootBranches.forEach((rb, idx) => {
        const label = rootBranches.length > 1 ? `Opening Branch ${idx + 1}` : "Opening Branch";
        wrap.appendChild(renderBranchBlock(rb, label));
      });

      const curIdx = state.move_index || 0;
      const totMoves = state.total_moves || 0;
      document.getElementById("counterLabel").textContent = `Move ${curIdx} / ${totMoves}`;

      const shouldScrollInsideTree = Boolean(opts.scrollMoveTree || opts.bringTreeIntoView);
      const activeEl = wrap.querySelector(".move-item.active");
      const maxScroll = Math.max(0, wrap.scrollHeight - wrap.clientHeight);

      if (shouldScrollInsideTree && activeEl && maxScroll > 0) {
        const wrapRect = wrap.getBoundingClientRect();
        const itemRect = activeEl.getBoundingClientRect();
        const relTop = (itemRect.top - wrapRect.top) + wrap.scrollTop;
        const relBottom = relTop + itemRect.height;
        const viewTop = wrap.scrollTop;
        const viewBottom = viewTop + wrap.clientHeight;

        if (relTop < viewTop) {
          wrap.scrollTop = Math.max(0, relTop - 8);
        } else if (relBottom > viewBottom) {
          wrap.scrollTop = Math.min(maxScroll, relBottom - wrap.clientHeight + 8);
        } else {
          wrap.scrollTop = Math.min(prevScrollTop, maxScroll);
        }
      } else {
        wrap.scrollTop = Math.min(prevScrollTop, maxScroll);
      }
    }

    function getActiveMoveChipText() {
      const hist = state.san_history || [];
      if (!hist.length || (state.move_index || 0) <= 0) {
        return "No move";
      }
      const curItem = hist[hist.length - 1];
      if (!curItem) return "No move";
      const prefix = curItem.color === "w" ? `${curItem.move_num}.` : `${curItem.move_num}...`;
      return `${prefix} ${curItem.san}`;
    }

    function renderNote() {
      const chipBtn = document.getElementById("noteMoveChip");
      const input = document.getElementById("noteInput");
      const actionBtn = document.getElementById("noteActionBtn");
      const cancelBtn = document.getElementById("cancelNoteBtn");
      const clearBtn = document.getElementById("clearNoteBtn");
      const status = document.getElementById("noteStatus");

      const hasMove = (state.move_index || 0) > 0 && Boolean(state.node_id);
      const savedNote = state.current_note || "";

      chipBtn.textContent = getActiveMoveChipText();
      chipBtn.disabled = !hasMove;

      if (!hasMove) {
        editingNote = false;
        input.value = "";
        input.readOnly = true;
        actionBtn.textContent = "Add Note";
        actionBtn.disabled = true;
        cancelBtn.style.display = "none";
        clearBtn.style.display = "none";
        status.textContent = "Select a move";
        return;
      }

      actionBtn.disabled = false;

      if (editingNote) {
        input.readOnly = false;
        actionBtn.textContent = "Save Note";
        cancelBtn.style.display = "inline-block";
        clearBtn.style.display = savedNote ? "inline-block" : "none";
        status.textContent = "Editing...";
        input.focus();
      } else {
        input.value = savedNote;
        input.readOnly = true;
        actionBtn.textContent = savedNote ? "Edit Note" : "Add Note";
        cancelBtn.style.display = "none";
        clearBtn.style.display = "none";
        status.textContent = savedNote ? "Saved" : "";
      }
    }

    function renderRepertoireSide(side, listId, countId, titleId, isOpen) {
      const listEl = document.getElementById(listId);
      const countEl = document.getElementById(countId);
      const titleEl = document.getElementById(titleId);
      const items = (state.repertoires && state.repertoires[side]) || [];
      const sideLabel = side === "white" ? "White" : (side === "general" ? "General" : "Black");

      countEl.textContent = String(items.length);
      titleEl.innerHTML = `${isOpen ? "&#9662;" : "&#9656;"} ${sideLabel} Collections`;
      listEl.classList.toggle("collapsed", !isOpen);
      listEl.innerHTML = "";

      if (!items.length) {
        const empty = document.createElement("div");
        empty.className = "badge";
        empty.textContent = `Nothing saved in ${sideLabel.toLowerCase()} yet.`;
        listEl.appendChild(empty);
        return;
      }

      items.forEach(item => {
        const row = document.createElement("div");
        row.className = "rep-item";

        const nameSpan = document.createElement("span");
        nameSpan.className = "rep-name";
        const gCount = typeof item.game_count === "number" ? item.game_count : 1;
        const isSoloGame = item.kind === "game";
        nameSpan.textContent = isSoloGame ? `♟ ${item.name}` : `📁 ${item.name} (${gCount} game${gCount === 1 ? "" : "s"})`;
        nameSpan.title = isSoloGame ? "Individual game" : "Collection";
        nameSpan.onclick = () => postAction("/load_repertoire", { side, name: item.name }, { bringTreeIntoView: true });

        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = "mini danger";
        delBtn.textContent = "X";
        delBtn.onclick = (e) => {
          e.stopPropagation();
          openConfirmModal(
            isSoloGame ? "Delete Game" : "Delete Collection",
            `Delete ${sideLabel} ${isSoloGame ? "game" : "collection"} "${item.name}"?`,
            "Delete",
            () => postAction("/delete_repertoire", { side, name: item.name }),
            "Cancel"
          );
        };

        row.appendChild(nameSpan);
        (side === "general" ? ["white", "black"] : ["general"]).forEach(target => {
          const tName = target === "white" ? "White" : (target === "black" ? "Black" : "General");
          const mv = document.createElement("button");
          mv.type = "button";
          mv.className = "mini";
          mv.textContent = target === "white" ? "To W" : (target === "black" ? "To B" : "To G");
          mv.title = target === "general"
            ? "Move to General (it will no longer be included in reviews)"
            : `Move to ${tName} (it will then appear in reviews)`;
          mv.onclick = (e) => {
            e.stopPropagation();
            openConfirmModal(
              "Move",
              target === "general"
                ? `Move "${item.name}" to General? It will no longer be included in your reviews.`
                : `Move "${item.name}" to ${tName}? It will then be included in your reviews.`,
              "Move",
              () => postAction("/move_collection", { from_side: side, name: item.name, to_side: target }),
              "Cancel"
            );
          };
          row.appendChild(mv);
        });
        row.appendChild(delBtn);
        listEl.appendChild(row);
      });
    }

    function renderRepertoires() {
      const active = state.active_repertoire;
      const repInput = document.getElementById("repNameInput");
      if (active && active.name) {
        const gIdx = typeof state.current_game_index === "number" && state.current_game_index >= 0
          ? ` · Game ${state.current_game_index + 1}`
          : "";
        document.getElementById("activeRepLabel").textContent = `${active.side}: ${active.name}${gIdx}`;
        if (document.activeElement !== repInput) {
          repInput.value = active.name;
        }
      } else {
        document.getElementById("activeRepLabel").textContent = "Nothing selected";
      }
      renderRepertoireSide("general", "generalRepList", "generalRepCount", "generalRepTitle", generalOpen);
      renderRepertoireSide("white", "whiteRepList", "whiteRepCount", "whiteRepTitle", whiteOpen);
      renderRepertoireSide("black", "blackRepList", "blackRepCount", "blackRepTitle", blackOpen);
    }

    function renderPgnClickableMoves() {
      const wrap = document.getElementById("pgnClickableMoves");
      const bar = document.getElementById("pgnCollectionBar");
      const selectEl = document.getElementById("pgnGameSelect");
      const counterEl = document.getElementById("pgnCollectionCounter");
      const headingEl = document.getElementById("pgnCollectionHeading");
      const prevBtn = document.getElementById("prevPgnGameBtn");
      const nextBtn = document.getElementById("nextPgnGameBtn");
      const saveBulkBtn = document.getElementById("saveEntireCollectionBtn");

      const games = Array.isArray(state.pgn_games) ? state.pgn_games : [];
      const curGameIdx = typeof state.current_game_index === "number" ? state.current_game_index : 0;

      const navEl = bar.querySelector(".pgn-collection-nav");
      const saveOneBtn = document.getElementById("saveImportedGameBtn");
      const singleImported = games.length === 1 && !(state.active_repertoire && state.active_repertoire.name);
      if (navEl) navEl.style.display = singleImported ? "none" : "";
      if (counterEl) counterEl.style.display = singleImported ? "none" : "";
      if (saveOneBtn) saveOneBtn.style.display = singleImported ? "block" : "none";

      if (singleImported) {
        bar.classList.add("visible");
        if (headingEl) headingEl.textContent = "Imported Game";
        if (saveBulkBtn) saveBulkBtn.style.display = "none";
      } else if (games.length > 1) {
        bar.classList.add("visible");
        if (headingEl) {
          headingEl.textContent = (state.active_repertoire && state.active_repertoire.name)
            ? `Collection: ${state.active_repertoire.name}`
            : "Imported Collection";
        }
        counterEl.textContent = `Game ${curGameIdx + 1} / ${games.length}`;
        prevBtn.disabled = curGameIdx <= 0;
        nextBtn.disabled = curGameIdx >= games.length - 1;
        if (saveBulkBtn) {
          saveBulkBtn.style.display = (state.active_repertoire && state.active_repertoire.name)
            ? "none"
            : "block";
        }

        selectEl.innerHTML = "";
        games.forEach((g, idx) => {
          const opt = document.createElement("option");
          opt.value = String(idx);
          const lbl = g.title || g.header || `Game ${idx + 1}`;
          opt.textContent = `${idx + 1}. ${lbl}`;
          if (idx === curGameIdx) opt.selected = true;
          selectEl.appendChild(opt);
        });
      } else {
        bar.classList.remove("visible");
      }

      wrap.innerHTML = "";
      const hist = state.san_history || [];
      if (!hist.length) {
        const empty = document.createElement("span");
        empty.className = "badge";
        empty.textContent = "No moves yet. Import a PGN or play moves on the board.";
        wrap.appendChild(empty);
        return;
      }

      const activeIdx = state.move_index || 0;

      hist.forEach((m, idx) => {
        const chip = document.createElement("span");
        chip.className = "move-item";
        const moveStep = idx + 1;
        if (moveStep === activeIdx) {
          chip.classList.add("active");
        }
        if (m.note && m.note.trim()) chip.classList.add("has-note");
        const prefix = m.color === "w" ? `${m.move_num}. ` : `${m.move_num}... `;
        chip.textContent = `${prefix}${m.san}`;
        chip.onclick = () => postAction("/jump_move", { index: moveStep });
        wrap.appendChild(chip);
      });
    }

    function render(opts = {}) {
      renderBoard();
      renderEval();
      renderMoves(opts);
      renderNote();
      renderRepertoires();
      renderPgnClickableMoves();
      syncAnalysisRookResponseUI();
      syncGameSideRooksState();
      syncDrawOfferUI();
      if (state.message) {
        document.getElementById("pgnStatus").textContent = state.message;
      }
    }

    document.getElementById("authTabLoginBtn").onclick = () => {
      authModeTab = "login";
      setAuthError("");
      syncAuthGateUI();
    };

    document.getElementById("authTabRegisterBtn").onclick = () => {
      authModeTab = "register";
      setAuthError("");
      syncAuthGateUI();
    };

    document.getElementById("authForm").onsubmit = handleAuthSubmit;

    document.getElementById("landLogoutBtn").onclick = async () => {
      await handleLogout();
    };

    function hasUnfinishedGameInProgress() {
      const hasOutcome = Boolean(gameResultInfo || state.game_over || state.game_outcome);
      if (hasOutcome) return false;
      return appScreenMode === "game" || (lastActivityMode === "game" && ((state.move_index || 0) > 0 || (state.total_moves || 0) > 0));
    }

    function guardLeaveActiveGame(destinationLabel, onProceed) {
      if (!hasUnfinishedGameInProgress()) {
        onProceed();
        return;
      }
      openConfirmModal(
        "Leave Active Game?",
        `You currently have an active game in progress. Leaving to ${destinationLabel} will exit your active game view. Continue?`,
        "Continue",
        async () => {
          await onProceed();
        },
        "Stay in Game"
      );
    }

    document.getElementById("landPlayGameBtn").onclick = () => {
      guardLeaveActiveGame("Play Game", () => showLandingStep("side"));
    };
    document.getElementById("landAnalysisBtn").onclick = () => {
      guardLeaveActiveGame("Analysis", () => enterAnalysisMode());
    };
    document.getElementById("landTrainBtn").onclick = () => {
      guardLeaveActiveGame("Train", () => showLandingStep("train"));
    };
    document.getElementById("landSettingsBtn").onclick = () => {
      openLandingSettings();
    };

    document.querySelectorAll("[data-back]").forEach(btn => {
      btn.onclick = () => showLandingStep(btn.getAttribute("data-back"));
    });

    document.getElementById("landSideWhiteBtn").onclick = () => {
      landingChosenSide = "white";
      document.getElementById("landOpponentTitle").textContent = "Play as White";
      showLandingStep("opponent");
    };

    document.getElementById("landSideBlackBtn").onclick = () => {
      landingChosenSide = "black";
      document.getElementById("landOpponentTitle").textContent = "Play as Black";
      showLandingStep("opponent");
    };

    document.getElementById("landOppHumanBtn").onclick = () => enterGameMode(landingChosenSide, "human");
    document.getElementById("landOppSfBtn").onclick = () => enterGameMode(landingChosenSide, "bot");

    document.getElementById("landTrainRepBtn").onclick = () => {
      autoRepertoireResponse = true;
      enterAnalysisMode();
      showToastMessage("Repertoire Practice ready — Auto Response ON");
    };

    document.getElementById("landTrainTheoryBtn").onclick = async () => {
      await enterTheoryMode();
    };

    document.getElementById("landSettingsBackBtn").onclick = () => {
      saveLandingSettings();
      showLandingStep("main");
    };

    document.getElementById("landSettingsDoneBtn").onclick = () => {
      saveLandingSettings();
      if (menuOverlayOpen) {
        closeMenuOverlay();
      } else {
        showLandingStep("main");
      }
    };

    document.getElementById("openLandingBtn").onclick = () => {
      if (!isAuthenticated) {
        syncAuthGateUI();
        return;
      }
      if (appScreenMode === "landing" && !menuOverlayOpen) {
        updateLandingGreeting(currentUsername);
        showLandingStep("main");
        syncMenuClasses();
      } else {
        openMenuFromCurrentView();
      }
    };

    document.getElementById("closeMenuXBtn").onclick = () => {
      closeMenuOverlay();
    };

    document.getElementById("gameMainMenuBtn").onclick = () => {
      openMenuFromCurrentView();
    };

    document.getElementById("theoryMenuBtn").onclick = () => {
      openMenuFromCurrentView();
    };

    document.getElementById("exitGameBtn").onclick = () => {
      if (appScreenMode !== "game" || gameResultInfo) return;
      const resigningSide = landingChosenSide === "black" ? "b" : "w";
      const winnerSide = resigningSide === "w" ? "b" : "w";
      const resCode = resigningSide === "w" ? "0-1" : "1-0";
      const reasonText = resigningSide === "w" ? "White resigned — Black wins" : "Black resigned — White wins";
      const opponentName = landingChosenOpponent === "human"
        ? (winnerSide === "w" ? "White" : "Black")
        : "your opponent";

      openConfirmModal(
        "Confirm Resignation",
        `If you resign, ${opponentName} will win the game. Are you sure you want to resign?`,
        "Resign",
        async () => {
          if (appScreenMode !== "game" || gameResultInfo) return;
          await sendGameAction("resign", { side: resigningSide });

          stopAutoPlay();
          gameResultInfo = {
            result: resCode,
            winner: winnerSide,
            reason: reasonText
          };
          rematchWaiting = false;
          rematchStatusMessage = "";
          setGameBanner(`${reasonText} (${resCode})`);
          renderBoard();
          syncMenuClasses();
          openGameOverModalNow();
        },
        "Cancel"
      );
    };

    document.getElementById("drawGameBtn").onclick = () => {
      if (appScreenMode !== "game" || gameResultInfo) return;
      const mySide = getMyGameSideChar();
      const senderLabel = mySide === "w" ? "White" : "Black";

      openConfirmModal(
        "Offer Draw",
        "Offering a draw proposes ending the active game as a draw (1/2-1/2). Do you want to offer a draw now?",
        "Offer Draw",
        async () => {
          if (appScreenMode !== "game" || gameResultInfo) return;
          await sendGameAction("offer_draw", { side: mySide });
          showToastMessage(`${senderLabel} offered a draw`);
        },
        "Cancel"
      );
    };

    document.getElementById("acceptDrawBtn").onclick = async () => {
      if (appScreenMode !== "game" || gameResultInfo) return;
      await sendGameAction("accept_draw", { side: getMyGameSideChar() });
      stopAutoPlay();
      gameResultInfo = {
        result: "1/2-1/2",
        winner: null,
        reason: "Game drawn by agreement"
      };
      rematchWaiting = false;
      rematchStatusMessage = "";
      setGameBanner("Game drawn by agreement (1/2-1/2)");
      renderBoard();
      syncMenuClasses();
      openGameOverModalNow();
    };

    document.getElementById("declineDrawBtn").onclick = async () => {
      if (appScreenMode !== "game" || gameResultInfo) return;
      await sendGameAction("decline_draw", { side: getMyGameSideChar() });
      syncDrawOfferUI();
      showToastMessage("Draw offer declined");
    };

    document.getElementById("newGameBarBtn").onclick = () => {
      if (appScreenMode !== "game") return;
      const hasActiveGame = !gameResultInfo && !state.game_over && !state.game_outcome && ((state.move_index || 0) > 0 || (state.total_moves || 0) > 0);
      if (!hasActiveGame) {
        startFreshGameSession();
        return;
      }
      openConfirmModal(
        "Start New Game?",
        "Starting a new game will abandon your current active game and reset the board. Are you sure you want to start a new game?",
        "New Game",
        async () => {
          if (appScreenMode !== "game") return;
          await startFreshGameSession();
        },
        "Cancel"
      );
    };

    document.getElementById("closeGameOverXBtn").onclick = () => {
      closeGameOverModalToBoard();
    };

    document.getElementById("rematchBtn").onclick = async () => {
      if (!gameResultInfo) return;
      if (landingChosenOpponent === "human") {
        rematchWaiting = true;
        rematchStatusMessage = "Rematch requested. Waiting for opponent...";
        openGameOverModalNow();
        clearRematchTimer();
        rematchDecisionTimer = setTimeout(async () => {
          rematchDecisionTimer = null;
          if (!rematchWaiting) return;
          rematchWaiting = false;
          rematchStatusMessage = "";
          await startFreshGameSession();
        }, 900);
      } else {
        await startFreshGameSession();
      }
    };

    document.getElementById("newGameBtn").onclick = async () => {
      await startFreshGameSession();
    };

    document.getElementById("gameOverMainMenuBtn").onclick = () => {
      closeGameOverModalToBoard();
      openMenuFromCurrentView();
    };

    document.getElementById("confirmPrimaryBtn").onclick = async () => {
      const fn = confirmActionCallback;
      closeConfirmModal();
      if (typeof fn === "function") {
        await fn();
      }
    };

    document.getElementById("confirmSecondaryBtn").onclick = async () => {
      const fn = confirmSecondaryCallback;
      closeConfirmModal();
      if (typeof fn === "function") {
        await fn();
      }
    };

    document.querySelectorAll("#promotionModal .promo-btn").forEach(btn => {
      btn.onclick = async () => {
        if (!pendingPromotionMove) return;
        const promoPiece = btn.getAttribute("data-promo") || "q";
        const { fromSq, toSq } = pendingPromotionMove;
        closePromotionModal();
        await finalizeMove(`${fromSq}${toSq}${promoPiece}`);
      };
    });

    document.getElementById("cancelPromoBtn").onclick = () => {
      closePromotionModal();
    };

    document.getElementById("noteMoveChip").onclick = async () => {
      if ((state.move_index || 0) > 0 && state.node_id) {
        await postAction("/jump_node", { node_id: state.node_id }, { bringTreeIntoView: true });
      }
    };

    document.getElementById("deleteMoveBtn").onclick = async () => {
      if (!state.node_id || (state.move_index || 0) <= 0) return;
      const chipLabel = getActiveMoveChipText();
      openConfirmModal(
        "Delete Move",
        `Delete move ${chipLabel} and any moves or branches that follow it?`,
        "Delete",
        () => postAction("/delete_move", { node_id: state.node_id }, { bringTreeIntoView: true }),
        "Cancel"
      );
    };

    document.getElementById("editPositionBtn").onclick = () => {
      openPositionEditor();
    };

    document.getElementById("closePosEditorXBtn").onclick = () => closePositionEditor();
    document.getElementById("posCancelBtn").onclick = () => closePositionEditor();

    document.querySelectorAll(".pos-piece-btn").forEach(btn => {
      btn.onclick = () => {
        posSelectedTool = btn.getAttribute("data-tool") || "ERASE";
        document.querySelectorAll(".pos-piece-btn").forEach(b => {
          b.classList.toggle("selected-tool", b === btn);
        });
      };
    });

    document.getElementById("posStartSetupBtn").onclick = () => {
      posDraftBoard = Object.assign({}, START_BOARD_MAP);
      document.getElementById("posTurnSelect").value = "w";
      renderPosEditGrid();
    };

    document.getElementById("posClearBoardBtn").onclick = () => {
      posDraftBoard = {};
      renderPosEditGrid();
    };

    document.getElementById("posApplyBtn").onclick = async () => {
      const turnVal = document.getElementById("posTurnSelect").value || "w";
      const boardCopy = Object.assign({}, posDraftBoard);
      closePositionEditor();
      await postAction("/set_position", { board: boardCopy, turn: turnVal }, { bringTreeIntoView: true });
    };

    document.getElementById("freeEditToggleBtn").onclick = async () => {
      const nextEnabled = !isFreeEditEnabled();
      await postAction("/set_free_edit_mode", { enabled: nextEnabled });
    };

    document.getElementById("saveGameChangesBtn").onclick = async () => {
      await postAction("/save_game_changes", {}, { bringTreeIntoView: true });
    };

    document.getElementById("theoryCategorySelect").onchange = (e) => {
      activeTheoryCategory = e.target.value;
      const cat = theoryCurriculum[activeTheoryCategory];
      const lessons = (cat && cat.lessons) || [];
      activeTheoryLessonId = lessons.length ? lessons[0].id : "";
      selectedHighlightIdsForClear = [];
      renderTheoryLessonView();
      if (authorModeActive) populateAuthorEditorForm(false);
    };

    document.getElementById("theoryLessonSelect").onchange = async (e) => {
      activeTheoryLessonId = e.target.value;
      selectedHighlightIdsForClear = [];
      markedSquares = [];
      renderBoard();
      renderTheoryLessonView();
      if (authorModeActive) populateAuthorEditorForm(false);
      const lesson = getCurrentLessonObject();
      if (lesson && lesson.stored_moves) {
        await loadTheoryLessonMovesOntoBoard(lesson);
      }
    };

    document.getElementById("theoryFontSizeSelect").onchange = (e) => {
      const box = document.getElementById("theoryTextContainer");
      if (box) box.style.fontSize = e.target.value || "1.06rem";
    };

    document.getElementById("theoryLoadMovesBtn").onclick = async () => {
      const lesson = getCurrentLessonObject();
      await loadTheoryLessonMovesOntoBoard(lesson);
    };

    document.getElementById("theoryHighlightBtn").onclick = async () => {
      await applyHighlightFromCurrentSelection();
    };

    document.getElementById("theoryColorDotBtn").onclick = (e) => {
      e.stopPropagation();
      const dd = document.getElementById("theoryColorDropdown");
      if (dd) dd.classList.toggle("open");
    };

    document.querySelectorAll(".color-swatch-choice").forEach(swatch => {
      swatch.onclick = (e) => {
        e.stopPropagation();
        currentHighlighterColor = swatch.getAttribute("data-color") || "#facc15";
        syncHighlighterSwatchUI();
        const dd = document.getElementById("theoryColorDropdown");
        if (dd) dd.classList.remove("open");
      };
    });

    document.addEventListener("click", (e) => {
      const dd = document.getElementById("theoryColorDropdown");
      if (dd && dd.classList.contains("open") && !e.target.closest(".highlighter-group")) {
        dd.classList.remove("open");
      }
    });

    document.getElementById("theoryClearHlBtn").onclick = async () => {
      await clearTheoryHighlights();
    };

    document.getElementById("theoryTextContainer").addEventListener("click", async (e) => {
      const sqLink = e.target.closest(".theory-sq-link");
      if (sqLink) {
        e.stopPropagation();
        toggleTheorySquareHighlight(sqLink.getAttribute("data-sq"));
        return;
      }

      const moveLink = e.target.closest(".theory-move-link");
      if (moveLink) {
        e.stopPropagation();
        const destSq = moveLink.getAttribute("data-dest-sq");
        if (destSq) {
          toggleTheorySquareHighlight(destSq);
          return;
        }
        const sanMove = moveLink.getAttribute("data-san-move");
        if (sanMove) {
          const lesson = getCurrentLessonObject();
          const movesList = lesson ? parseStoredSanMovesList(lesson.stored_moves) : [];
          const matchIdx = movesList.findIndex(m => m.replace(/[+#!?]+$/, "") === sanMove.replace(/[+#!?]+$/, ""));
          if (matchIdx >= 0) {
            await jumpTheoryBoardToMoveNumber(matchIdx + 1);
          } else {
            await postAction("/move", { move: sanMove });
          }
          return;
        }
      }

      const markEl = e.target.closest("mark.theory-hl");
      if (markEl) {
        const idsAttr = markEl.getAttribute("data-hl-ids") || "";
        const ids = idsAttr.split(",").map(s => s.trim()).filter(Boolean);
        if (!ids.length) return;

        const alreadySelected = ids.every(id => selectedHighlightIdsForClear.includes(id));
        if (alreadySelected) {
          selectedHighlightIdsForClear = selectedHighlightIdsForClear.filter(id => !ids.includes(id));
        } else {
          selectedHighlightIdsForClear = ids.slice();
        }
        renderTheoryLessonView();
      }
    });

    document.getElementById("theoryTakeNoteBtn").onclick = () => {
      const drawer = document.getElementById("theoryNoteDrawer");
      const isOpen = drawer.style.display !== "none";
      drawer.style.display = isOpen ? "none" : "block";
      if (!isOpen) {
        document.getElementById("theoryNoteInput").focus();
      }
    };

    document.getElementById("theoryCloseNoteBtn").onclick = () => {
      document.getElementById("theoryNoteDrawer").style.display = "none";
    };

    document.getElementById("theorySaveNoteBtn").onclick = async () => {
      await persistCurrentUserTheoryData("Note saved");
    };

    document.getElementById("theoryResetBoardBtn").onclick = async () => {
      markedSquares = [];
      const lesson = getCurrentLessonObject();
      if (lesson && lesson.stored_moves) {
        await loadTheoryLessonMovesOntoBoard(lesson);
      } else {
        await postAction("/reset");
      }
    };

    document.getElementById("theoryFlipBtn").onclick = () => {
      flipped = !flipped;
      renderBoard();
      renderEval();
    };

    document.getElementById("theorySfMoveBtn").onclick = async () => {
      await postAction("/stockfish_move");
    };

    document.getElementById("theoryAuthorToggleBtn").onclick = () => {
      if (authorModeActive) {
        closeAuthorEditorDrawer();
      } else if (authorVerifiedPin) {
        openAuthorEditorDrawer(false);
      } else {
        openAuthorPinModal();
      }
    };

    document.getElementById("authorPinCancelBtn").onclick = () => closeAuthorPinModal();

    document.getElementById("authorPinSubmitBtn").onclick = async () => {
      const pinVal = document.getElementById("authorPinInput").value.trim();
      if (!pinVal) {
        showToastMessage("Enter Author PIN");
        return;
      }
      try {
        const res = await fetch("/verify_author_pin", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ pin: pinVal })
        });
        const data = await res.json();
        if (res.ok && data && data.authorized) {
          authorVerifiedPin = pinVal;
          closeAuthorPinModal();
          openAuthorEditorDrawer(false);
          showToastMessage("Author Mode unlocked");
        } else {
          showToastMessage("Invalid Author PIN");
        }
      } catch (e) {
        showToastMessage("Error verifying PIN");
      }
    };

    document.getElementById("authorPinInput").addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        document.getElementById("authorPinSubmitBtn").click();
      }
    });

    document.querySelectorAll(".author-meta-pill").forEach(pill => {
      pill.onclick = () => {
        const field = pill.getAttribute("data-meta-field");
        toggleAuthorMetaEditor(field);
      };
    });

    document.querySelectorAll("[data-close-meta='true']").forEach(btn => {
      btn.onclick = () => {
        expandedAuthorMetaField = null;
        syncAuthorMetaPillsAndInputs();
      };
    });

    document.getElementById("authorTopicTitleInput").addEventListener("input", syncAuthorMetaPillsAndInputs);
    document.getElementById("authorLessonTitleInput").addEventListener("input", syncAuthorMetaPillsAndInputs);
    document.getElementById("authorStoredMovesInput").addEventListener("input", syncAuthorMetaPillsAndInputs);

    document.getElementById("authorNewLessonBtn").onclick = () => {
      populateAuthorEditorForm(true);
      expandedAuthorMetaField = "lesson";
      syncAuthorMetaPillsAndInputs();
      document.getElementById("authorLessonTitleInput").focus();
      showToastMessage("New lesson draft ready — fill in Title, Moves, and Paragraphs");
    };

    document.getElementById("authorNewTopicBtn").onclick = () => {
      const topicName = prompt("Enter new topic name (e.g. Endgames):");
      if (!topicName || !topicName.trim()) return;
      const cleanName = topicName.trim();
      const slug = cleanName.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "") || "topic";
      if (!theoryCurriculum[slug]) {
        theoryCurriculum[slug] = {
          title: cleanName,
          lessons: [
            {
              id: `${slug}_intro`,
              title: `${cleanName} — Overview`,
              stored_moves: "",
              paragraphs: ["Add your lesson notes here."]
            }
          ]
        };
      }
      activeTheoryCategory = slug;
      activeTheoryLessonId = theoryCurriculum[slug].lessons[0].id;
      renderTheoryLessonView();
      populateAuthorEditorForm(false);
    };

    document.getElementById("authorExpandBtn").onclick = () => toggleAuthorFullscreen();
    document.getElementById("authorExitBtn").onclick = () => closeAuthorEditorDrawer();
    document.getElementById("authorSaveCurriculumBtn").onclick = async () => await saveSharedCurriculumFromAuthor();
    document.getElementById("authorDeleteLessonBtn").onclick = async () => await deleteCurrentLessonFromAuthor();

    document.getElementById("startBtn").onclick = () => postAction("/jump_start", {}, { scrollMoveTree: true });
    document.getElementById("backBtn").onclick = () => postAction("/step_back", {}, { scrollMoveTree: true });
    document.getElementById("playPauseBtn").onclick = () => toggleAutoPlay();
    document.getElementById("forwardBtn").onclick = () => postAction("/step_forward", {}, { scrollMoveTree: true });
    document.getElementById("endBtn").onclick = () => postAction("/jump_end", {}, { scrollMoveTree: true });
    document.getElementById("resetBtn").onclick = () => postAction("/reset");
    document.getElementById("flipBtn").onclick = () => { flipped = !flipped; renderBoard(); renderEval(); };

    document.getElementById("noteActionBtn").onclick = async () => {
      if ((state.move_index || 0) <= 0 || !state.node_id) return;
      const input = document.getElementById("noteInput");
      if (!editingNote) {
        editingNote = true;
        input.value = state.current_note || "";
        renderNote();
      } else {
        const val = input.value;
        editingNote = false;
        await postAction("/save_note", { note: val });
      }
    };

    document.getElementById("cancelNoteBtn").onclick = () => {
      editingNote = false;
      renderNote();
    };

    document.getElementById("clearNoteBtn").onclick = async () => {
      editingNote = false;
      await postAction("/save_note", { note: "" });
    };

    document.getElementById("addToCollectionBtn").onclick = () => {
      openCollectionModal("single");
    };

    document.getElementById("createCollectionBtn").onclick = () => {
      openCollectionModal("create");
    };

    document.getElementById("saveEntireCollectionBtn").onclick = () => {
      openCollectionModal("bulk");
    };

    document.getElementById("saveImportedGameBtn").onclick = () => {
      const g = (Array.isArray(state.pgn_games) && state.pgn_games[0]) || {};
      window.prefillGameTitle = String(g.title || g.label || window.lastImportedName || "").trim();
      openCollectionModal("single");
    };

    document.getElementById("closeColModalXBtn").onclick = () => closeCollectionModal();
    document.getElementById("colCancelBtn").onclick = () => closeCollectionModal();

    document.getElementById("colPickWhiteBtn").onclick = () => showCollectionStepForSide("white");
    document.getElementById("colPickBlackBtn").onclick = () => showCollectionStepForSide("black");
    document.getElementById("colPickGeneralBtn").onclick = () => showCollectionStepForSide("general");

    document.getElementById("colBackToSideBtn").onclick = () => {
      colModalSide = null;
      document.getElementById("colStepCollection").style.display = "none";
      document.getElementById("colStepSide").style.display = "block";
    };

    document.getElementById("colExistingSelect").onchange = (e) => {
      if (e.target.value) {
        document.getElementById("colNewNameInput").value = e.target.value;
      }
    };

    document.getElementById("colConfirmSaveBtn").onclick = async () => {
      if (!colModalSide) return;
      const chosenSide = colModalSide;
      const isBulk = colModalMode === "bulk";
      const existingVal = document.getElementById("colExistingSelect").value.trim();
      const newNameVal = document.getElementById("colNewNameInput").value.trim();
      const gameTitleVal = document.getElementById("colGameTitleInput").value.trim();
      const isCreate = colModalMode === "create";
      const isSolo = !isBulk && !isCreate && existingVal === "__game__";
      const finalColName = isSolo ? gameTitleVal : (isBulk ? (newNameVal || existingVal) : (isCreate ? newNameVal : existingVal));

      if (!finalColName) {
        showToastMessage(isCreate ? "Enter a name for the new collection" : (isBulk ? "Choose or enter a collection name" : "Choose a collection to save into"));
        return;
      }
      const boardHasGame = (Array.isArray(state.move_tree) && state.move_tree.length > 0) || Boolean(state.has_fen);
      if (!isBulk && !(isCreate && !boardHasGame) && !gameTitleVal) {
        showToastMessage("Enter a name for this game or line");
        return;
      }
      if (isCreate) {
        const existingList = (state.repertoires && state.repertoires[chosenSide]) || [];
        if (existingList.some(it => (it.name || "").toLowerCase() === finalColName.toLowerCase())) {
          showToastMessage("A collection with that name already exists. Use Save Game / Line to add to it.");
          return;
        }
      }

      document.getElementById("repNameInput").value = finalColName;
      closeCollectionModal();

      if (isBulk) {
        await postAction("/save_entire_collection", { side: chosenSide, name: finalColName }, { bringTreeIntoView: true });
      } else if (isCreate) {
        await postAction("/create_collection", { side: chosenSide, name: finalColName, game_title: gameTitleVal }, { bringTreeIntoView: true });
      } else {
        await postAction(
          "/add_to_collection",
          { side: chosenSide, name: finalColName, game_title: gameTitleVal, standalone: isSolo },
          { bringTreeIntoView: true }
        );
      }
    };

    document.getElementById("toggleGeneralRep").onclick = () => { generalOpen = !generalOpen; renderRepertoires(); };
    document.getElementById("toggleWhiteRep").onclick = () => { whiteOpen = !whiteOpen; renderRepertoires(); };
    document.getElementById("toggleBlackRep").onclick = () => { blackOpen = !blackOpen; renderRepertoires(); };

    document.getElementById("prevPgnGameBtn").onclick = async () => {
      const curIdx = typeof state.current_game_index === "number" ? state.current_game_index : 0;
      if (curIdx > 0) {
        await postAction("/select_pgn_game", { game_index: curIdx - 1 }, { bringTreeIntoView: true });
      }
    };

    document.getElementById("nextPgnGameBtn").onclick = async () => {
      const games = Array.isArray(state.pgn_games) ? state.pgn_games : [];
      const curIdx = typeof state.current_game_index === "number" ? state.current_game_index : 0;
      if (curIdx < games.length - 1) {
        await postAction("/select_pgn_game", { game_index: curIdx + 1 }, { bringTreeIntoView: true });
      }
    };

    document.getElementById("pgnGameSelect").onchange = async (e) => {
      const targetIdx = parseInt(e.target.value, 10);
      if (!Number.isNaN(targetIdx)) {
        await postAction("/select_pgn_game", { game_index: targetIdx }, { bringTreeIntoView: true });
      }
    };

    function triggerDownloadPgn(pgnText, suggestedFilename) {
      const finalPgn = pgnText || lastExportedPgn || "";
      if (!finalPgn) return;
      const blob = new Blob([finalPgn], { type: "application/x-chess-pgn;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = suggestedFilename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      document.getElementById("pgnStatus").textContent = `Downloaded ${suggestedFilename}`;
    }

    function openExportScopeModal() {
      const stagedCount = Number(state.staged_collection_count || 0);
      const gamesCount = Array.isArray(state.pgn_games) ? state.pgn_games.length : 0;
      const totalCount = Math.max(stagedCount, gamesCount);
      const badge = document.getElementById("exportCollectionCountBadge");
      if (badge) {
        badge.textContent = totalCount > 1 ? `${totalCount} games` : "All games";
      }
      document.getElementById("exportScopeModal").classList.add("open");
      syncMenuClasses();
    }

    function closeExportScopeModal() {
      document.getElementById("exportScopeModal").classList.remove("open");
      syncMenuClasses();
    }

    document.getElementById("exportPgnBtn").onclick = async () => {
      const stagedCount = Number(state.staged_collection_count || 0);
      const gamesCount = Array.isArray(state.pgn_games) ? state.pgn_games.length : 0;
      if (stagedCount > 1 || gamesCount > 1) {
        openExportScopeModal();
        return;
      }
      const data = await postAction("/export_pgn", { scope: "single" });
      if (data && data.pgn) {
        lastExportedPgn = data.pgn;
        triggerDownloadPgn(data.pgn, `${roomName()}_line.pgn`);
      }
    };

    document.getElementById("exportSingleLineBtn").onclick = async () => {
      closeExportScopeModal();
      const data = await postAction("/export_pgn", { scope: "single" });
      if (data && data.pgn) {
        lastExportedPgn = data.pgn;
        triggerDownloadPgn(data.pgn, `${roomName()}_game.pgn`);
      }
    };

    document.getElementById("exportEntireCollectionBtn").onclick = async () => {
      closeExportScopeModal();
      const data = await postAction("/export_pgn", { scope: "collection" });
      if (data && data.pgn) {
        lastExportedPgn = data.pgn;
        const repName = (state.active_repertoire && state.active_repertoire.name) || roomName();
        const safeName = repName.replace(/[^a-z0-9_-]+/gi, "_") || "collection";
        triggerDownloadPgn(data.pgn, `${safeName}_collection.pgn`);
      }
    };

    document.getElementById("closeExportScopeXBtn").onclick = () => closeExportScopeModal();
    document.getElementById("exportScopeCancelBtn").onclick = () => closeExportScopeModal();

    const pgnFileInput = document.getElementById("pgnFileInput");
    document.getElementById("importPgnBtn").onclick = () => {
      pgnFileInput.value = "";
      pgnFileInput.click();
    };

    pgnFileInput.onchange = async (e) => {
      const file = e.target.files && e.target.files[0];
      if (!file) return;
      const text = await file.text();
      if (!text.trim()) return;
      window.lastImportedName = file.name.replace(/\.(pgn|txt)$/i, "").replace(/[_]+/g, " ").trim();
      await postAction("/import_pgn", { pgn: text }, { bringTreeIntoView: true });
    };

    document.addEventListener("keydown", async (e) => {
      if (!isAuthenticated) return;
      if (e.key === "Escape") {
        if (document.getElementById("collectionModal").classList.contains("open")) {
          closeCollectionModal();
          return;
        }
        if (document.getElementById("exportScopeModal").classList.contains("open")) {
          closeExportScopeModal();
          return;
        }
        if (document.getElementById("positionEditorModal").classList.contains("open")) {
          closePositionEditor();
          return;
        }
        if (document.getElementById("authorPinModal").classList.contains("open")) {
          closeAuthorPinModal();
          return;
        }
        if (document.getElementById("confirmModal").classList.contains("open")) {
          closeConfirmModal();
          return;
        }
        if (gameOverModalOpen) {
          closeGameOverModalToBoard();
          return;
        }
        if (menuOverlayOpen) {
          closeMenuOverlay();
          return;
        }
      }
      if (isModalBlockingInteraction()) return;
      const tag = (e.target && e.target.tagName || "").toLowerCase();
      if (tag === "input" || tag === "textarea" || tag === "select") return;
      if (e.key === "ArrowLeft") await postAction("/step_back", {}, { scrollMoveTree: true });
      else if (e.key === "ArrowRight") await postAction("/step_forward", {}, { scrollMoveTree: true });
      else if (e.key === " ") { e.preventDefault(); toggleAutoPlay(); }
    });

    if (typeof state.pgn === "string") {
      lastExportedPgn = state.pgn;
    }
    showLandingStep("main");
    updateLandingGreeting(currentUsername);
    syncTheoryAccountBadge();
    syncAuthGateUI();
    syncMenuClasses();
    render();
    if (!isAuthenticated) {
      setTimeout(() => {
        const uInp = document.getElementById("authUsernameInput");
        if (uInp) uInp.focus();
      }, 30);
    }
  </script>
<div id="reviewBadge" role="link" tabindex="0" style="display:none;position:fixed;left:12px;top:70vh;z-index:9999;background:#4c8bf5;color:#fff;padding:10px 14px;border-radius:999px;font:600 14px system-ui,sans-serif;box-shadow:0 2px 8px rgba(0,0,0,.4);cursor:grab;touch-action:none;user-select:none;-webkit-user-select:none;white-space:nowrap"></div>
<script>
(function(){
  var b=document.getElementById("reviewBadge"),endAt=0,mode="",timer=null,POS="cw_review_pos";
  function clock(s){s=Math.max(0,Math.floor(s));var h=Math.floor(s/3600),m=Math.floor(s%3600/60),x=s%60;return h+":"+(m<10?"0":"")+m+":"+(x<10?"0":"")+x}
  function clamp(){var w=window.innerWidth,h=window.innerHeight,r=b.getBoundingClientRect();
    var l=Math.min(Math.max(4,r.left),Math.max(4,w-r.width-4)),t=Math.min(Math.max(4,r.top),Math.max(4,h-r.height-4));
    b.style.left=l+"px";b.style.top=t+"px";b.style.bottom="auto"}
  function place(){var p=null;try{p=JSON.parse(localStorage.getItem(POS)||"null")}catch(e){}
    if(p&&typeof p.x==="number"){b.style.left=Math.round(p.x*window.innerWidth)+"px";b.style.top=Math.round(p.y*window.innerHeight)+"px"}
    else{b.style.left="12px";b.style.top=(window.innerHeight-b.offsetHeight-12)+"px"}
    clamp()}
  function tick(){if(mode!=="wait")return;var left=(endAt-Date.now())/1000;
    if(left<=0){mode="";refresh();return}
    b.textContent=(b.dataset.rest==="1"?"Try again in ":"Next review ")+clock(left)}
  function show(){b.style.display="block";clamp()}
  function refresh(){
    fetch("/review/summary").then(function(r){return r.ok?r.json():null}).then(function(s){
      if(timer){clearInterval(timer);timer=null}
      if(!s||!s.total){b.style.display="none";return}
      if(s.active){mode="due";b.style.background="#1fa35c";b.style.boxShadow="0 0 0 3px rgba(31,163,92,.35),0 2px 8px rgba(0,0,0,.4)";
        b.textContent="Review due \u00b7 "+s.active.lines+(s.active.lines==1?" line":" lines");show();return}
      b.style.background="#4c8bf5";b.style.boxShadow="0 2px 8px rgba(0,0,0,.4)";
      if(s.next_in){mode="wait";endAt=Date.now()+s.next_in*1000;b.dataset.rest=s.resting?"1":"0";tick();show();timer=setInterval(tick,1000)}
      else{mode="";b.textContent="Review";show()}
    }).catch(function(){b.style.display="none"});
  }
  // drag to move; a plain tap opens Review
  var st=null;
  b.addEventListener("pointerdown",function(e){var r=b.getBoundingClientRect();st={id:e.pointerId,x:e.clientX,y:e.clientY,l:r.left,t:r.top,drag:false}});
  b.addEventListener("pointermove",function(e){if(!st||e.pointerId!==st.id)return;
    if(!st.drag){if(Math.hypot(e.clientX-st.x,e.clientY-st.y)<6)return;st.drag=true;try{b.setPointerCapture(st.id)}catch(x){}b.style.cursor="grabbing"}
    b.style.left=(st.l+e.clientX-st.x)+"px";b.style.top=(st.t+e.clientY-st.y)+"px";b.style.bottom="auto";clamp();e.preventDefault()});
  b.addEventListener("pointerup",function(e){if(!st||e.pointerId!==st.id)return;var d=st.drag;st=null;b.style.cursor="grab";
    if(d){var r=b.getBoundingClientRect();try{localStorage.setItem(POS,JSON.stringify({x:r.left/window.innerWidth,y:r.top/window.innerHeight}))}catch(x){}}
    else{location.href="/review"}});
  b.addEventListener("pointercancel",function(){st=null;b.style.cursor="grab"});
  b.addEventListener("keydown",function(e){if(e.key==="Enter")location.href="/review"});
  window.addEventListener("resize",place);
  var origFetch=window.fetch;
  window.fetch=function(){
    var p=origFetch.apply(this,arguments);
    try{
      var u=String(arguments[0]&&arguments[0].url||arguments[0]);
      if(/\/(login|register|logout|save_repertoire|save_entire_collection|add_to_collection|delete_repertoire|move_collection|import_pgn)/.test(u)&&u.indexOf("/review")<0){
        p.then(function(){setTimeout(refresh,400)},function(){});
      }
    }catch(e){}
    return p;
  };
  document.addEventListener("visibilitychange",function(){if(!document.hidden)refresh()});
  setInterval(function(){if(!document.hidden)refresh()},60000);
  place();refresh();
})();
</script>
</body>
</html>
"""

review.register(app, _current_user, require_auth_api)


@app.teardown_request
def _clear_request_user(_exc):
    db.set_request_user(None)


@app.errorhandler(PermissionError)
def _handle_permission_error(exc):
    return jsonify({"status": "error", "message": str(exc) or "Not allowed."}), 403


@app.errorhandler(Exception)
def _handle_unexpected_error(exc):
    from werkzeug.exceptions import HTTPException
    if isinstance(exc, HTTPException):
        return exc
    app.logger.exception("Unhandled error")
    return jsonify({"status": "error", "message": "Server error. Please try again."}), 500


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", "5000")),
        debug=os.environ.get("FLASK_DEBUG", "") == "1",
    )