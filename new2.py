import json
import os
import threading
from flask import Flask, jsonify, render_template_string, request
from new1 import ChessBoardSession

app = Flask(__name__)

sessions = {}
sessions_lock = threading.Lock()
theory_lock = threading.Lock()
curriculum_lock = threading.Lock()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
THEORY_STORE_PATH = os.path.join(BASE_DIR, "theory_notes.json")
CURRICULUM_STORE_PATH = os.path.join(BASE_DIR, "theory_curriculum.json")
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
    with open(CURRICULUM_STORE_PATH, "w", encoding="utf-8") as f:
        json.dump(curriculum_obj, f, indent=2, ensure_ascii=False)


def _load_or_init_curriculum():
    if not os.path.exists(CURRICULUM_STORE_PATH):
        seeded = json.loads(json.dumps(DEFAULT_CURRICULUM))
        try:
            _save_curriculum_store(seeded)
        except Exception:
            pass
        return seeded
    try:
        with open(CURRICULUM_STORE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return _sanitize_curriculum(data)
    except Exception:
        return json.loads(json.dumps(DEFAULT_CURRICULUM))


def _load_theory_store():
    if not os.path.exists(THEORY_STORE_PATH):
        return {}
    try:
        with open(THEORY_STORE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_theory_store(data):
    with open(THEORY_STORE_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def _clean_user_key(raw_user):
    cleaned = "".join(c for c in str(raw_user or "username").strip() if c.isalnum() or c in ("-", "_", "."))
    return cleaned[:48] if cleaned else "username"


def sanitize_room(raw_room):
    if not raw_room:
        return "main"
    cleaned = "".join(c for c in str(raw_room).strip() if c.isalnum() or c in ("-", "_"))
    return cleaned[:32] if cleaned else "main"


def get_session(raw_room):
    room_id = sanitize_room(raw_room)
    with sessions_lock:
        if room_id not in sessions:
            sessions[room_id] = ChessBoardSession()
        return sessions[room_id], room_id


def _req_data():
    return request.get_json(silent=True) or {}


def _base_payload(session, room_id, status="ok", message=""):
    payload = session.to_payload(status=status)
    payload["room"] = room_id
    payload["repertoires"] = session.list_repertoires()
    payload["staged_collection_count"] = len(getattr(session, "staged_collection_games", []) or [])
    if message:
        payload["message"] = message
    return payload


@app.route("/")
def index():
    session, room_id = get_session(request.args.get("room", "main"))
    payload = _base_payload(session, room_id)
    return render_template_string(HTML_TEMPLATE, initial_state=payload)


@app.route("/state")
def state():
    session, room_id = get_session(request.args.get("room", "main"))
    return jsonify(_base_payload(session, room_id))


@app.route("/theory_curriculum", methods=["GET"])
def get_theory_curriculum():
    with curriculum_lock:
        curr = _load_or_init_curriculum()
    return jsonify({"status": "ok", "curriculum": curr})


@app.route("/verify_author_pin", methods=["POST"])
def verify_author_pin():
    data = _req_data()
    pin = str(data.get("pin", "")).strip()
    if pin and pin == str(THEORY_AUTHOR_PIN):
        return jsonify({"status": "ok", "authorized": True})
    return jsonify({"status": "unauthorized", "authorized": False, "message": "Invalid author PIN."}), 403


@app.route("/save_theory_curriculum", methods=["POST"])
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
def get_theory_data():
    user_key = _clean_user_key(request.args.get("user", "username"))
    with theory_lock:
        store = _load_theory_store()
        user_entry = store.get(user_key, {"lessons": {}})
    return jsonify({"status": "ok", "user": user_key, "lessons": user_entry.get("lessons", {})})


@app.route("/save_theory_data", methods=["POST"])
def save_theory_data():
    data = _req_data()
    user_key = _clean_user_key(data.get("user", "username"))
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

    with theory_lock:
        store = _load_theory_store()
        if user_key not in store or not isinstance(store[user_key], dict):
            store[user_key] = {"lessons": {}}
        if "lessons" not in store[user_key] or not isinstance(store[user_key]["lessons"], dict):
            store[user_key]["lessons"] = {}
        store[user_key]["lessons"][lesson_id] = {
            "highlights": clean_highlights,
            "note": note,
        }
        _save_theory_store(store)
        user_lessons = store[user_key]["lessons"]

    return jsonify({"status": "saved", "user": user_key, "lessons": user_lessons})


@app.route("/set_free_edit_mode", methods=["POST"])
def set_free_edit_mode():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    ok, msg = session.set_free_edit_mode(bool(data.get("enabled", False)))
    return jsonify(_base_payload(session, room_id, status="mode_updated" if ok else "mode_error", message=msg))


@app.route("/set_position", methods=["POST"])
def set_position():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    ok, msg = session.apply_custom_position(
        board_map=data.get("board"),
        fen_str=data.get("fen", ""),
        turn=data.get("turn", "w"),
    )
    if ok:
        session.evaluate_position(depth=10, movetime=0.1)
    return jsonify(_base_payload(session, room_id, status="position_set" if ok else "position_error", message=msg))


@app.route("/save_game_changes", methods=["POST"])
def save_game_changes():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    ok, msg = session.save_changes_to_open_game(game_title=data.get("game_title", ""))
    return jsonify(_base_payload(session, room_id, status="game_saved" if ok else "game_save_error", message=msg))


@app.route("/delete_move", methods=["POST"])
def delete_move():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    ok, msg = session.delete_move_subtree(node_id=data.get("node_id"))
    if ok:
        session.evaluate_position(depth=10, movetime=0.1)
    return jsonify(_base_payload(session, room_id, status="move_deleted" if ok else "move_delete_error", message=msg))


@app.route("/move", methods=["POST"])
def move():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    ok = session.play_move(data.get("move", ""))
    if ok:
        session.evaluate_position(depth=10, movetime=0.1)
    return jsonify(_base_payload(session, room_id, status="ok" if ok else "illegal"))


@app.route("/repertoire_move", methods=["POST"])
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


@app.route("/next_branch", methods=["POST"])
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
def jump_node():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    ok = session.jump_to_node(data.get("node_id", ""))
    return jsonify(_base_payload(session, room_id, status="jumped_node" if ok else "invalid_node"))


@app.route("/promote_branch", methods=["POST"])
def promote_branch():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    ok = session.promote_branch(data.get("node_id", ""))
    msg = "Branch promoted to main line." if ok else "Could not promote branch."
    return jsonify(_base_payload(session, room_id, status="promoted" if ok else "promote_error", message=msg))


@app.route("/stockfish_move", methods=["POST"])
def stockfish_move():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    ok = session.play_stockfish_move(depth=12, movetime=0.2)
    if ok:
        session.evaluate_position(depth=10, movetime=0.1)
    return jsonify(_base_payload(session, room_id, status="sf_moved" if ok else "no_engine"))


@app.route("/eval", methods=["POST"])
def eval_pos():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    session.evaluate_position(depth=14, movetime=0.2)
    return jsonify(_base_payload(session, room_id, status="evaluated"))


@app.route("/save_note", methods=["POST"])
def save_note():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    ok, msg = session.save_current_note(data.get("note", ""))
    return jsonify(_base_payload(session, room_id, status="note_saved" if ok else "note_error", message=msg))


@app.route("/add_to_collection", methods=["POST"])
def add_to_collection():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    side = data.get("side")
    name = data.get("name")
    game_title = data.get("game_title")
    ok, msg = session.add_current_game_to_collection(side=side, name=name, game_title=game_title)
    return jsonify(_base_payload(session, room_id, status="col_added" if ok else "col_error", message=msg))


@app.route("/save_repertoire", methods=["POST"])
def save_repertoire():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    ok, msg = session.save_repertoire(data.get("side", ""), data.get("name", ""), game_title=data.get("game_title", ""))
    return jsonify(_base_payload(session, room_id, status="rep_saved" if ok else "rep_error", message=msg))


@app.route("/load_repertoire", methods=["POST"])
def load_repertoire():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    ok, msg = session.load_repertoire(data.get("side", "white"), data.get("name", ""))
    return jsonify(_base_payload(session, room_id, status="rep_loaded" if ok else "rep_error", message=msg))


@app.route("/delete_repertoire", methods=["POST"])
def delete_repertoire():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    ok, msg = session.delete_repertoire(data.get("side", "white"), data.get("name", ""))
    return jsonify(_base_payload(session, room_id, status="rep_deleted" if ok else "rep_error", message=msg))


@app.route("/export_pgn", methods=["POST"])
def export_pgn():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    pgn_str = session.export_pgn(
        event_name=data.get("event", "Chess Studio Line"),
        white_name=data.get("white", "White"),
        black_name=data.get("black", "Black"),
    )
    payload = _base_payload(session, room_id, status="pgn_exported", message="PGN exported and saved.")
    payload["pgn"] = pgn_str
    return jsonify(payload)


@app.route("/import_pgn", methods=["POST"])
def import_pgn():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    ok, msg = session.import_pgn(data.get("pgn", ""))
    return jsonify(_base_payload(session, room_id, status="pgn_imported" if ok else "pgn_error", message=msg))


@app.route("/select_pgn_game", methods=["POST"])
def select_pgn_game():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    ok, msg = session.select_pgn_game(data.get("game_index", 0))
    return jsonify(_base_payload(session, room_id, status="pgn_game_selected" if ok else "pgn_error", message=msg))


@app.route("/step_back", methods=["POST"])
def step_back():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    session.step_backward()
    return jsonify(_base_payload(session, room_id, status="stepped_back"))


@app.route("/step_forward", methods=["POST"])
def step_forward():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    session.step_forward()
    return jsonify(_base_payload(session, room_id, status="stepped_forward"))


@app.route("/jump_start", methods=["POST"])
def jump_start():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    session.jump_to_start()
    return jsonify(_base_payload(session, room_id, status="jumped_start"))


@app.route("/jump_end", methods=["POST"])
def jump_end():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    session.jump_to_end()
    return jsonify(_base_payload(session, room_id, status="jumped_end"))


@app.route("/jump_move", methods=["POST"])
def jump_move():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    session.jump_to_index(data.get("index", 0))
    return jsonify(_base_payload(session, room_id, status="jumped_move"))


@app.route("/reset", methods=["POST"])
def reset():
    data = _req_data()
    session, room_id = get_session(data.get("room") or request.args.get("room", "main"))
    session.reset_board()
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
      resize: vertical;
      scroll-behavior: smooth;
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
      scroll-behavior: smooth;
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

    body.landing-mode .landing-backdrop,
    body.menu-open .landing-backdrop {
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
                    <input type="text" id="landUsernameInput" value="username" style="max-width:155px;" />
                  </div>
                  <div class="landing-setting-row">
                    <span>Show Evaluation Bar</span>
                    <input type="checkbox" id="landEvalToggle" checked />
                  </div>
                  <div class="landing-setting-row">
                    <span>Auto-flip for Black</span>
                    <input type="checkbox" id="landAutoFlipBlack" checked />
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

          <div class="game-banner-strip" id="gameBannerStrip"></div>
        </div>
      </div>
    </div>

    <div class="side-col">
      <div class="card">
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
          <strong>Repertoires</strong>
          <span id="activeRepLabel" class="badge">Nothing selected</span>
        </div>
        <div class="form-row">
          <input type="text" id="repNameInput" placeholder="Collection name (e.g. Collection 1)" />
          <button type="button" id="addToCollectionBtn" class="primary">Add to Collection / Save Line</button>
        </div>
        <div class="btn-row">
          <button type="button" class="mini" id="freeEditToggleBtn" title="Allow off-line moves/branches or enforce strict repertoire moves">Mode: Strict Line</button>
          <button type="button" class="mini primary" id="saveGameChangesBtn" style="display:none;" title="Save edits back to the currently open collection game">Save to Game</button>
        </div>
        <div class="rep-sections">
          <div class="rep-col">
            <button type="button" class="rep-toggle" id="toggleWhiteRep">
              <span id="whiteRepTitle">&#9656; White Repertoires</span>
              <span id="whiteRepCount" class="badge">0</span>
            </button>
            <div class="rep-body collapsed" id="whiteRepList"></div>
          </div>
          <div class="rep-col">
            <button type="button" class="rep-toggle" id="toggleBlackRep">
              <span id="blackRepTitle">&#9656; Black Repertoires</span>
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

  <!-- Add to Collection / Save Line Modal -->
  <div class="col-modal-backdrop" id="collectionModal" onclick="closeCollectionModal()">
    <div class="col-modal-card" onclick="event.stopPropagation()">
      <button type="button" class="modal-close-x" id="closeColModalXBtn" title="Close">&times;</button>

      <div id="colStepSide">
        <div class="col-modal-title">Add to Collection / Save Line</div>
        <div class="col-modal-sub">Is this game or line for <strong>White</strong> or <strong>Black</strong>?</div>
        <div class="col-side-grid">
          <button type="button" class="primary col-side-btn" id="colPickWhiteBtn">White</button>
          <button type="button" class="primary col-side-btn" id="colPickBlackBtn">Black</button>
        </div>
      </div>

      <div id="colStepCollection" style="display:none;">
        <div class="landing-top" style="margin-bottom:6px;">
          <span class="col-modal-title" id="colChosenSideTitle" style="margin-bottom:0;">White Collection</span>
          <button type="button" class="mini" id="colBackToSideBtn">Side</button>
        </div>
        <div class="col-modal-sub" id="colChosenSideHint">Choose an existing collection or create a new one, and give this game a title.</div>

        <div class="col-field-block">
          <label class="col-field-label" for="colExistingSelect">Select Existing Collection</label>
          <select id="colExistingSelect"></select>
        </div>

        <div class="col-divider">or create new collection</div>

        <div class="col-field-block">
          <label class="col-field-label" for="colNewNameInput">New Collection Name</label>
          <input type="text" id="colNewNameInput" placeholder="e.g. Collection 1" />
        </div>

        <div class="col-field-block">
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

  <div class="theory-popup-toast" id="appToast">Coming soon</div>

  <script>
    const INITIAL_STATE = {{ initial_state | tojson }};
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
    let selectedSq = null;
    let markedSquares = [];
    let invalidSquareFlash = null;
    let previewBoardOverride = null;
    let revertingInvalidMove = false;
    let autoRepertoireResponse = false;
    let whiteOpen = false;
    let blackOpen = false;
    let editingNote = false;
    let isPlaying = false;
    let playTimer = null;
    let playBusy = false;
    let lastExportedPgn = "";
    let currentUsername = localStorage.getItem("chess_studio_username") || "username";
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

    // Voice Recognition & Speech Synthesis state
    const SpeechRecClass = window.SpeechRecognition || window.webkitSpeechRecognition || null;
    let voiceModeActive = false;
    let speechRecognizer = null;
    let voiceSpeaking = false;
    let voiceProcessingMove = false;
    let voiceRestartTimer = null;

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
          if (typeof state.pgn === "string") {
            lastExportedPgn = state.pgn;
          }
          editingNote = false;
          render();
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

      if (isModalBlockingInteraction() || pendingPromotionMove || gameResultInfo || state.game_over) {
        return;
      }

      voiceProcessingMove = true;
      stopVoiceRecognitionInstance();

      try {
        const prevNodeId = state.node_id;
        await finalizeMove(spokenRaw, { fromVoice: true });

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
          await postAction("/step_forward", {}, { keepAutoPlay: true });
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

    function isGameCurrentlyActive() {
      return (appScreenMode === "game" || (menuOverlayOpen && lastActivityMode === "game")) && !gameResultInfo && !state.game_over;
    }

    function isModalBlockingInteraction() {
      return (
        appScreenMode === "landing" ||
        menuOverlayOpen ||
        document.getElementById("collectionModal").classList.contains("open") ||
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

    function openCollectionModal() {
      const hasMoves = Array.isArray(state.move_tree) && state.move_tree.length > 0;
      const hasCustomFen = Boolean(state.has_fen);
      if (!hasMoves && !hasCustomFen) {
        showToastMessage("Play or import moves before saving to a collection");
        return;
      }

      colModalSide = null;
      document.getElementById("colStepSide").style.display = "block";
      document.getElementById("colStepCollection").style.display = "none";

      const typedName = document.getElementById("repNameInput").value.trim();
      document.getElementById("colNewNameInput").value = typedName;
      document.getElementById("colGameTitleInput").value = "";

      document.getElementById("collectionModal").classList.add("open");
      syncMenuClasses();
    }

    function closeCollectionModal() {
      colModalSide = null;
      document.getElementById("collectionModal").classList.remove("open");
      syncMenuClasses();
    }

    function showCollectionStepForSide(side) {
      colModalSide = side;
      const sideLabel = side === "black" ? "Black" : "White";
      document.getElementById("colStepSide").style.display = "none";
      document.getElementById("colStepCollection").style.display = "block";
      document.getElementById("colChosenSideTitle").textContent = `${sideLabel} Collection`;
      document.getElementById("colChosenSideHint").textContent =
        `Pick an existing ${sideLabel} collection or type a new collection name, and enter a title for this game.`;

      const selectEl = document.getElementById("colExistingSelect");
      const list = ((state.repertoires && state.repertoires[side]) || []);
      selectEl.innerHTML = "";

      if (!list.length) {
        const opt = document.createElement("option");
        opt.value = "";
        opt.textContent = `No ${sideLabel} collections yet — type a new name below`;
        selectEl.appendChild(opt);
        selectEl.disabled = true;
      } else {
        selectEl.disabled = false;
        const placeholderOpt = document.createElement("option");
        placeholderOpt.value = "";
        placeholderOpt.textContent = `-- Select ${sideLabel} collection --`;
        selectEl.appendChild(placeholderOpt);

        const activeName = state.active_repertoire && state.active_repertoire.side === side
          ? state.active_repertoire.name
          : "";

        list.forEach(item => {
          const opt = document.createElement("option");
          opt.value = item.name;
          const gCount = item.game_count || 1;
          opt.textContent = `${item.name} (${gCount} game${gCount === 1 ? "" : "s"})`;
          if (item.name === activeName) {
            opt.selected = true;
          }
          selectEl.appendChild(opt);
        });
      }

      const gameTitleInput = document.getElementById("colGameTitleInput");
      gameTitleInput.focus();
    }

    function getStateSignature(payload) {
      if (!payload) return "";
      const lastMv = Array.isArray(payload.last_move) ? payload.last_move.join("-") : "";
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
        payload.free_edit_mode ? "1" : "0"
      ].join("|");
    }

    function shouldPollTwoPlayerState() {
      return (
        appScreenMode === "game" &&
        landingChosenOpponent === "human" &&
        !isModalBlockingInteraction() &&
        !pendingPromotionMove &&
        !gameResultInfo &&
        !state.game_over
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

    function getLegalCastlingUciForVisualSide(visualSide) {
      if (appScreenMode !== "game" || gameResultInfo || state.game_over) return null;
      const mySideChar = landingChosenSide === "black" ? "b" : "w";
      if (state.turn !== mySideChar) return null;

      const legal = state.legal_moves || [];
      const turn = state.turn;
      if (!turn || !legal.length) return null;

      const boardSideOnVisualSide =
        visualSide === "left"
          ? (flipped ? "kingside" : "queenside")
          : (flipped ? "queenside" : "kingside");

      const candidatesByTurnAndSide = {
        w: {
          kingside: ["e1g1", "e1h1"],
          queenside: ["e1c1", "e1a1"],
        },
        b: {
          kingside: ["e8g8", "e8h8"],
          queenside: ["e8c8", "e8a8"],
        },
      };

      const possible = (candidatesByTurnAndSide[turn] && candidatesByTurnAndSide[turn][boardSideOnVisualSide]) || [];
      for (const uci of possible) {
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
      const showCloseX = hasEnteredActivity && (menuOverlayOpen || appScreenMode === "landing");
      document.body.classList.toggle("landing-mode", appScreenMode === "landing");
      document.body.classList.toggle("game-mode", appScreenMode === "game");
      document.body.classList.toggle("theory-mode", appScreenMode === "theory");
      document.body.classList.toggle("menu-open", showCloseX);
      document.body.classList.toggle("menu-locked", isModalBlockingInteraction());
      syncRookShaftLabels();
      syncGameSideRooksState();
      syncTwoPlayerPolling();
    }

    function openMenuFromCurrentView() {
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
        if (!dragInfo.moved && Math.hypot(dx, dy) > 4) {
          dragInfo.moved = true;
          rookEl.classList.add("dragging");
        }
        if (!dragInfo.moved) return;

        const rect = rookEl.getBoundingClientRect();
        const pad = 8;
        const maxLeft = Math.max(pad, window.innerWidth - rect.width - pad);
        const maxTop = Math.max(pad, window.innerHeight - rect.height - pad);
        const nextLeft = Math.min(maxLeft, Math.max(pad, dragInfo.origLeft + dx));
        const nextTop = Math.min(maxTop, Math.max(pad, dragInfo.origTop + dy));
        rookEl.style.left = `${nextLeft}px`;
        rookEl.style.top = `${nextTop}px`;
      });

      document.addEventListener("mouseup", () => {
        if (!dragInfo) return;
        if (dragInfo.moved) {
          suppressNextClick = true;
          setTimeout(() => {
            suppressNextClick = false;
          }, 0);
        }
        rookEl.classList.remove("dragging");
        dragInfo = null;
      });

      rookEl.querySelectorAll("[data-rook-section]").forEach(secEl => {
        secEl.addEventListener("click", (e) => {
          e.stopPropagation();
          if (suppressNextClick || isModalBlockingInteraction()) return;
          const section = secEl.getAttribute("data-rook-section");
          if (section === "shaft") {
            postAction("/stockfish_move");
          } else if (section === "upper-cone") {
            setVoiceMode(!voiceModeActive);
          } else if (section === "upper-plinth") {
            autoRepertoireResponse = !autoRepertoireResponse;
            syncAnalysisRookResponseUI();
            if (autoRepertoireResponse && !hasLoadedRepertoireMaterial()) {
              showToastMessage("Auto Response ON — import a PGN or load a repertoire first");
            } else {
              showToastMessage(autoRepertoireResponse ? "Auto Response enabled" : "Manual Response enabled");
            }
          } else {
            showToastMessage("Coming soon");
          }
        });
      });
    })();

    (function setupGameSideRooks() {
      const boardEl = document.getElementById("board");
      if (!boardEl) return;

      let activeDrag = null;
      let suppressClickForRook = null;

      function isPointerOverBoard(clientX, clientY) {
        const rect = boardEl.getBoundingClientRect();
        return (
          clientX >= rect.left &&
          clientX <= rect.right &&
          clientY >= rect.top &&
          clientY <= rect.bottom
        );
      }

      document.querySelectorAll(".rook-widget.game-side-rook").forEach(rookEl => {
        const visualSide = rookEl.getAttribute("data-castle-side");

        rookEl.addEventListener("mousedown", (e) => {
          if (e.button !== 0 || appScreenMode !== "game" || isModalBlockingInteraction()) return;
          const castleUci = getLegalCastlingUciForVisualSide(visualSide);
          const rect = rookEl.getBoundingClientRect();
          activeDrag = {
            el: rookEl,
            visualSide,
            castleUci,
            canCastleDrag: Boolean(castleUci),
            startX: e.clientX,
            startY: e.clientY,
            origLeft: rect.left,
            origTop: rect.top,
            width: rect.width,
            height: rect.height,
            startedDragging: false
          };
          e.preventDefault();
        });

        rookEl.querySelectorAll("[data-rook-section]").forEach(secEl => {
          secEl.addEventListener("click", (e) => {
            e.stopPropagation();
            if (suppressClickForRook === rookEl || isModalBlockingInteraction()) return;
            showToastMessage("Coming soon");
          });
        });
      });

      document.addEventListener("mousemove", (e) => {
        if (!activeDrag) return;
        const dx = e.clientX - activeDrag.startX;
        const dy = e.clientY - activeDrag.startY;
        if (!activeDrag.startedDragging && Math.hypot(dx, dy) > 4) {
          if (!activeDrag.canCastleDrag) {
            return;
          }
          activeDrag.startedDragging = true;
          activeDrag.el.style.width = `${activeDrag.width}px`;
          activeDrag.el.style.height = `${activeDrag.height}px`;
          activeDrag.el.style.right = "auto";
          activeDrag.el.style.left = `${activeDrag.origLeft}px`;
          activeDrag.el.style.top = `${activeDrag.origTop}px`;
          activeDrag.el.classList.add("dragging-castle");
        }
        if (!activeDrag.startedDragging) return;

        activeDrag.el.style.left = `${activeDrag.origLeft + dx}px`;
        activeDrag.el.style.top = `${activeDrag.origTop + dy}px`;
        boardEl.classList.toggle("castle-drop-target", isPointerOverBoard(e.clientX, e.clientY));
      });

      document.addEventListener("mouseup", async (e) => {
        if (!activeDrag) return;
        const finished = activeDrag;
        activeDrag = null;
        boardEl.classList.remove("castle-drop-target");

        const droppedOnBoard = finished.startedDragging && isPointerOverBoard(e.clientX, e.clientY);
        const uciToPlay = finished.castleUci;

        finished.el.classList.remove("dragging-castle");
        finished.el.style.left = "";
        finished.el.style.right = "";
        finished.el.style.top = "";
        finished.el.style.width = "";
        finished.el.style.height = "";

        if (finished.startedDragging) {
          suppressClickForRook = finished.el;
          setTimeout(() => {
            if (suppressClickForRook === finished.el) {
              suppressClickForRook = null;
            }
          }, 0);
        }

        if (droppedOnBoard && uciToPlay && getLegalCastlingUciForVisualSide(finished.visualSide) === uciToPlay) {
          selectedSq = null;
          await finalizeMove(uciToPlay);
        }
      });
    })();

    function syncHighlighterDotUI() {
      const dotBtn = document.getElementById("theoryColorDotBtn");
      if (dotBtn) {
        dotBtn.style.background = currentHighlighterColor;
      }
      document.querySelectorAll(".color-swatch-choice").forEach(btn => {
        btn.classList.toggle("active", btn.getAttribute("data-color") === currentHighlighterColor);
      });
    }

    function normalizeHighlights(rawList, lesson = null) {
      if (!Array.isArray(rawList)) return [];
      const out = [];
      rawList.forEach((item, idx) => {
        if (!item || typeof item !== "object") return;
        const pIdx = Number(item.para_idx);
        const start = Number(item.start);
        const end = Number(item.end);
        if (!Number.isInteger(pIdx) || pIdx < 0) return;
        if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start || start < 0) return;
        let maxLen = end;
        if (lesson && Array.isArray(lesson.paragraphs) && lesson.paragraphs[pIdx]) {
          maxLen = lesson.paragraphs[pIdx].length;
        }
        const safeStart = Math.max(0, Math.min(start, maxLen));
        const safeEnd = Math.max(safeStart, Math.min(end, maxLen));
        if (safeEnd <= safeStart) return;
        const hid = String(item.id || `hl_${pIdx}_${safeStart}_${safeEnd}_${idx}`);
        const color = String(item.color || "#facc15").trim() || "#facc15";
        out.push({ id: hid, para_idx: pIdx, start: safeStart, end: safeEnd, color });
      });
      return out;
    }

    function ensureValidTheorySelection() {
      const catKeys = Object.keys(theoryCurriculum);
      if (!catKeys.length) return;
      if (!theoryCurriculum[activeTheoryCategory]) {
        activeTheoryCategory = catKeys[0];
      }
      const lessons = theoryCurriculum[activeTheoryCategory].lessons || [];
      if (!lessons.some(l => l.id === activeTheoryLessonId)) {
        activeTheoryLessonId = lessons.length ? lessons[0].id : "";
      }
    }

    function getCurrentTheoryLesson() {
      ensureValidTheorySelection();
      const cat = theoryCurriculum[activeTheoryCategory];
      if (!cat || !Array.isArray(cat.lessons) || !cat.lessons.length) return null;
      return cat.lessons.find(l => l.id === activeTheoryLessonId) || cat.lessons[0];
    }

    async function loadTheoryCurriculum() {
      try {
        const res = await fetch("/theory_curriculum");
        const data = await res.json();
        if (data && data.curriculum && Object.keys(data.curriculum).length) {
          theoryCurriculum = data.curriculum;
        }
      } catch (e) {}
      ensureValidTheorySelection();
      populateTheorySelectors();
    }

    function populateTheorySelectors() {
      ensureValidTheorySelection();
      const catSel = document.getElementById("theoryCategorySelect");
      const lessonSel = document.getElementById("theoryLessonSelect");

      catSel.innerHTML = "";
      Object.entries(theoryCurriculum).forEach(([key, catObj]) => {
        const opt = document.createElement("option");
        opt.value = key;
        opt.textContent = catObj.title || key;
        catSel.appendChild(opt);
      });
      catSel.value = activeTheoryCategory;

      const cat = theoryCurriculum[activeTheoryCategory];
      const lessons = (cat && cat.lessons) || [];
      lessonSel.innerHTML = "";
      lessons.forEach(lesson => {
        const opt = document.createElement("option");
        opt.value = lesson.id;
        opt.textContent = lesson.title;
        lessonSel.appendChild(opt);
      });
      if (activeTheoryLessonId) {
        lessonSel.value = activeTheoryLessonId;
      }
    }

    function updateAuthorMetaPillsDisplay() {
      const topicVal = document.getElementById("authorTopicTitleInput").value.trim() || "Untitled Topic";
      const lessonVal = document.getElementById("authorLessonTitleInput").value.trim() || "Untitled Lesson";
      const movesVal = document.getElementById("authorStoredMovesInput").value.trim() || "None";

      document.getElementById("authorPillTopicVal").textContent = topicVal;
      document.getElementById("authorPillLessonVal").textContent = lessonVal;
      document.getElementById("authorPillMovesVal").textContent = movesVal;
    }

    function setExpandedAuthorMetaField(fieldName) {
      expandedAuthorMetaField = fieldName || null;

      const map = {
        topic: { pill: "authorPillTopic", box: "authorInlineTopicBox", input: "authorTopicTitleInput" },
        lesson: { pill: "authorPillLesson", box: "authorInlineLessonBox", input: "authorLessonTitleInput" },
        moves: { pill: "authorPillMoves", box: "authorInlineMovesBox", input: "authorStoredMovesInput" },
      };

      Object.entries(map).forEach(([key, ids]) => {
        const isOpen = key === expandedAuthorMetaField;
        document.getElementById(ids.pill).classList.toggle("active-pill", isOpen);
        document.getElementById(ids.box).classList.toggle("open", isOpen);
      });

      updateAuthorMetaPillsDisplay();

      if (expandedAuthorMetaField && map[expandedAuthorMetaField]) {
        const inp = document.getElementById(map[expandedAuthorMetaField].input);
        if (inp) {
          inp.focus();
          inp.select();
        }
      }
    }

    function syncAuthorExpandUI() {
      const drawer = document.getElementById("authorEditorDrawer");
      const expandBtn = document.getElementById("authorExpandBtn");
      drawer.classList.toggle("fullscreen-mode", authorFullscreen);
      expandBtn.textContent = authorFullscreen ? "Compact" : "Expand";
    }

    function syncAuthorEditorForm(forceNewLesson = false) {
      const drawer = document.getElementById("authorEditorDrawer");
      const toggleBtn = document.getElementById("theoryAuthorToggleBtn");
      if (!authorModeActive) {
        drawer.classList.remove("open");
        setExpandedAuthorMetaField(null);
        toggleBtn.textContent = "Author Mode";
        toggleBtn.classList.remove("primary");
        return;
      }

      drawer.classList.add("open");
      syncAuthorExpandUI();
      toggleBtn.textContent = "Author Active";
      toggleBtn.classList.add("primary");

      const cat = theoryCurriculum[activeTheoryCategory] || { title: "", lessons: [] };
      document.getElementById("authorTopicTitleInput").value = cat.title || "";

      if (forceNewLesson || authorDraftNewLesson) {
        document.getElementById("authorLessonTitleInput").value = "";
        document.getElementById("authorStoredMovesInput").value = "";
        document.getElementById("authorParagraphsInput").value = "";
        updateAuthorMetaPillsDisplay();
        setExpandedAuthorMetaField("lesson");
        return;
      }

      const lesson = getCurrentTheoryLesson();
      document.getElementById("authorLessonTitleInput").value = lesson ? lesson.title : "";
      document.getElementById("authorStoredMovesInput").value = lesson ? (lesson.stored_moves || "") : "";
      document.getElementById("authorParagraphsInput").value = lesson && Array.isArray(lesson.paragraphs)
        ? lesson.paragraphs.join("\n\n")
        : "";
      setExpandedAuthorMetaField(null);
    }

    (function enableAuthorWindowDragEverySideAndPreventBackgroundScroll() {
      const drawer = document.getElementById("authorEditorDrawer");
      const header = document.getElementById("authorDragHeader");
      const minW = 360;
      const minH = 280;
      const margin = 8;

      let dragState = null;

      function beginDrag(mode, e) {
        if (authorFullscreen) return;
        const rect = drawer.getBoundingClientRect();
        dragState = {
          mode,
          startX: e.clientX,
          startY: e.clientY,
          origLeft: rect.left,
          origTop: rect.top,
          origWidth: rect.width,
          origHeight: rect.height
        };
        e.preventDefault();
        e.stopPropagation();
      }

      header.addEventListener("mousedown", (e) => {
        if (e.target && e.target.closest && e.target.closest("button")) return;
        beginDrag("move", e);
      });

      drawer.querySelectorAll(".author-edge[data-resize]").forEach(edgeEl => {
        edgeEl.addEventListener("mousedown", (e) => {
          const dir = edgeEl.getAttribute("data-resize");
          if (dir) beginDrag(`resize-${dir}`, e);
        });
      });

      document.addEventListener("mousemove", (e) => {
        if (!dragState) return;
        const dx = e.clientX - dragState.startX;
        const dy = e.clientY - dragState.startY;
        const maxW = Math.max(minW, window.innerWidth - margin * 2);
        const maxH = Math.max(minH, window.innerHeight - margin * 2);

        if (dragState.mode === "move") {
          const maxLeft = Math.max(margin, window.innerWidth - dragState.origWidth - margin);
          const maxTop = Math.max(margin, window.innerHeight - dragState.origHeight - margin);
          const nextLeft = Math.min(maxLeft, Math.max(margin, dragState.origLeft + dx));
          const nextTop = Math.min(maxTop, Math.max(margin, dragState.origTop + dy));
          drawer.style.left = `${nextLeft}px`;
          drawer.style.top = `${nextTop}px`;
          return;
        }

        const dir = dragState.mode.replace("resize-", "");
        let left = dragState.origLeft;
        let top = dragState.origTop;
        let width = dragState.origWidth;
        let height = dragState.origHeight;

        if (dir.includes("e")) {
          width = Math.min(maxW, Math.max(minW, dragState.origWidth + dx));
          if (left + width > window.innerWidth - margin) {
            width = Math.max(minW, window.innerWidth - margin - left);
          }
        }
        if (dir.includes("s")) {
          height = Math.min(maxH, Math.max(minH, dragState.origHeight + dy));
          if (top + height > window.innerHeight - margin) {
            height = Math.max(minH, window.innerHeight - margin - top);
          }
        }
        if (dir.includes("w")) {
          const proposedLeft = dragState.origLeft + dx;
          const proposedWidth = dragState.origWidth - dx;
          if (proposedWidth < minW) {
            width = minW;
            left = dragState.origLeft + (dragState.origWidth - minW);
          } else if (proposedLeft < margin) {
            left = margin;
            width = dragState.origLeft + dragState.origWidth - margin;
          } else {
            left = proposedLeft;
            width = proposedWidth;
          }
        }
        if (dir.includes("n")) {
          const proposedTop = dragState.origTop + dy;
          const proposedHeight = dragState.origHeight - dy;
          if (proposedHeight < minH) {
            height = minH;
            top = dragState.origTop + (dragState.origHeight - minH);
          } else if (proposedTop < margin) {
            top = margin;
            height = dragState.origTop + dragState.origHeight - margin;
          } else {
            top = proposedTop;
            height = proposedHeight;
          }
        }

        drawer.style.left = `${left}px`;
        drawer.style.top = `${top}px`;
        drawer.style.width = `${width}px`;
        drawer.style.height = `${height}px`;
      });

      document.addEventListener("mouseup", () => {
        dragState = null;
      });

      drawer.addEventListener("wheel", (e) => {
        if (!drawer.classList.contains("open")) return;
        const deltaY = e.deltaY || 0;
        const deltaX = e.deltaX || 0;
        let el = e.target;
        let scrollTarget = null;

        while (el && el !== drawer) {
          if (el instanceof HTMLElement) {
            const style = window.getComputedStyle(el);
            const canScrollY = (style.overflowY === "auto" || style.overflowY === "scroll") && el.scrollHeight > el.clientHeight + 1;
            if (canScrollY) {
              scrollTarget = el;
              break;
            }
          }
          el = el.parentElement;
        }

        if (!scrollTarget) {
          e.preventDefault();
          return;
        }

        const atTop = scrollTarget.scrollTop <= 0;
        const atBottom = scrollTarget.scrollTop + scrollTarget.clientHeight >= scrollTarget.scrollHeight - 1;

        if ((deltaY < 0 && atTop) || (deltaY > 0 && atBottom) || (deltaY === 0 && deltaX !== 0)) {
          e.preventDefault();
        }
      }, { passive: false });
    })();

    function getParagraphCharOffsetsFromDomNode(paraEl, targetNode, targetOffset) {
      const walker = document.createTreeWalker(paraEl, NodeFilter.SHOW_TEXT, null);
      let cumulative = 0;
      let node;
      while ((node = walker.nextNode())) {
        const len = node.nodeValue ? node.nodeValue.length : 0;
        if (node === targetNode) {
          return cumulative + Math.max(0, Math.min(targetOffset, len));
        }
        cumulative += len;
      }
      return cumulative;
    }

    function getSelectionRangeInParagraph(paraEl) {
      const sel = window.getSelection();
      if (!sel || sel.rangeCount === 0 || sel.isCollapsed) return null;
      const range = sel.getRangeAt(0);
      if (!paraEl.contains(range.startContainer) || !paraEl.contains(range.endContainer)) {
        return null;
      }
      const start = getParagraphCharOffsetsFromDomNode(paraEl, range.startContainer, range.startOffset);
      const end = getParagraphCharOffsetsFromDomNode(paraEl, range.endContainer, range.endOffset);
      const lo = Math.min(start, end);
      const hi = Math.max(start, end);
      if (hi <= lo) return null;
      return { start: lo, end: hi };
    }

    function toggleBoardSquareHighlight(sq) {
      if (isModalBlockingInteraction()) return;
      const normalized = String(sq || "").trim().toLowerCase();
      if (!/^[a-h][1-8]$/.test(normalized)) return;
      if (markedSquares.includes(normalized)) {
        markedSquares = markedSquares.filter(s => s !== normalized);
      } else {
        markedSquares.push(normalized);
      }
      renderBoard();
      renderTheoryContent();
    }

    function formatSegmentWithInteractiveTokens(segText) {
      const tokenRegex = /(?<![A-Za-z0-9])(?:\.{2,3}\s*)?(?:O-O-O|O-O|[KQRBN][a-h]?[1-8]?x?[a-h][1-8](?:=[QRBN])?[+#]?|[a-h][1-8]x[a-h][1-8](?:=[QRBN])?[+#]?|[a-h][1-8](?:-[a-h][1-8])+|[a-h][1-8])(?![A-Za-z0-9])/g;
      let lastIdx = 0;
      let out = "";
      let m;
      while ((m = tokenRegex.exec(segText)) !== null) {
        const rawMatch = m[0];
        const startPos = m.index;
        if (startPos > lastIdx) {
          out += escapeHtml(segText.slice(lastIdx, startPos));
        }
        const cleaned = rawMatch.replace(/^\.{2,3}\s*/, "").replace(/[+#]$/, "");
        if (/^[a-h][1-8]$/i.test(cleaned)) {
          const sqLower = cleaned.toLowerCase();
          const isMarked = markedSquares.includes(sqLower);
          out += `<span class="theory-sq-link${isMarked ? " sq-active" : ""}" data-sq="${escapeHtml(sqLower)}" title="Click to toggle highlight on ${escapeHtml(sqLower)}">${escapeHtml(rawMatch)}</span>`;
        } else {
          out += `<span class="theory-move-link" data-move="${escapeHtml(cleaned)}" title="Click to view ${escapeHtml(cleaned)} on the board">${escapeHtml(rawMatch)}</span>`;
        }
        lastIdx = startPos + rawMatch.length;
      }
      if (lastIdx < segText.length) {
        out += escapeHtml(segText.slice(lastIdx));
      }
      return out;
    }

    async function handleTheoryMoveClick(moveToken) {
      if (isModalBlockingInteraction()) return;
      const normalizedTarget = String(moveToken || "").trim().toLowerCase();
      if (!normalizedTarget) return;

      const treeNodes = state.move_tree || [];
      const exactMatch = treeNodes.find(n => String(n.san || "").replace(/[+#]$/, "").toLowerCase() === normalizedTarget);
      if (exactMatch && exactMatch.id) {
        await postAction("/jump_node", { node_id: exactMatch.id });
        return;
      }

      const chainParts = normalizedTarget.split("-").filter(Boolean);
      if (chainParts.length >= 2) {
        const lastSq = chainParts[chainParts.length - 1];
        const prevSq = chainParts[chainParts.length - 2];
        const sqMatch = treeNodes.find(n => {
          const s = String(n.san || "").replace(/[+#x]$/, "").toLowerCase();
          return s.endsWith(lastSq) || s.includes(lastSq);
        });
        if (sqMatch && sqMatch.id) {
          await postAction("/jump_node", { node_id: sqMatch.id });
          return;
        }
        if (/^[a-h][1-8]$/.test(prevSq)) {
          toggleBoardSquareHighlight(prevSq);
        }
        if (/^[a-h][1-8]$/.test(lastSq)) {
          toggleBoardSquareHighlight(lastSq);
        }
      }
    }

    function renderTheoryContent() {
      const lesson = getCurrentTheoryLesson();
      if (!lesson) return;
      const savedEntry = userTheorySavedLessons[lesson.id] || { highlights: [], note: "" };
      const highlights = normalizeHighlights(savedEntry.highlights, lesson);
      const container = document.getElementById("theoryTextContainer");
      container.style.fontSize = document.getElementById("theoryFontSizeSelect").value || "1.06rem";

      let html = `<h3>${escapeHtml(lesson.title)}</h3>`;
      lesson.paragraphs.forEach((para, pIdx) => {
        const paraHls = highlights
          .filter(h => h.para_idx === pIdx)
          .sort((a, b) => (a.start - b.start) || (b.end - a.end));

        let cursor = 0;
        let built = "";
        paraHls.forEach(hl => {
          if (hl.start < cursor) return;
          if (hl.start > cursor) {
            built += formatSegmentWithInteractiveTokens(para.slice(cursor, hl.start));
          }
          const snippet = para.slice(hl.start, hl.end);
          const isSel = selectedHighlightIdsForClear.includes(hl.id);
          const selClass = isSel ? " selected-for-clear" : "";
          built += `<mark class="theory-hl${selClass}" data-hl-id="${escapeHtml(hl.id)}" style="background:${escapeHtml(hl.color)};">${formatSegmentWithInteractiveTokens(snippet)}</mark>`;
          cursor = hl.end;
        });
        if (cursor < para.length) {
          built += formatSegmentWithInteractiveTokens(para.slice(cursor));
        }
        html += `<p data-para-idx="${pIdx}">${built}</p>`;
      });

      container.innerHTML = html;

      container.querySelectorAll("span.theory-sq-link").forEach(sqEl => {
        sqEl.addEventListener("click", (e) => {
          e.stopPropagation();
          if (isModalBlockingInteraction()) return;
          const sqCode = sqEl.getAttribute("data-sq") || "";
          toggleBoardSquareHighlight(sqCode);
        });
      });

      container.querySelectorAll("span.theory-move-link").forEach(moveEl => {
        moveEl.addEventListener("click", async (e) => {
          e.stopPropagation();
          if (isModalBlockingInteraction()) return;
          const mv = moveEl.getAttribute("data-move") || "";
          await handleTheoryMoveClick(mv);
        });
      });

      container.querySelectorAll("mark.theory-hl").forEach(markEl => {
        markEl.addEventListener("click", (e) => {
          if (e.target && e.target.closest && (
            e.target.closest("span.theory-move-link") ||
            e.target.closest("span.theory-sq-link")
          )) return;
          e.stopPropagation();
          if (isModalBlockingInteraction()) return;
          const hlId = markEl.getAttribute("data-hl-id") || "";
          if (!hlId) return;
          if (selectedHighlightIdsForClear.includes(hlId)) {
            selectedHighlightIdsForClear = selectedHighlightIdsForClear.filter(x => x !== hlId);
          } else {
            selectedHighlightIdsForClear.push(hlId);
          }
          renderTheoryContent();
        });
      });

      const noteInput = document.getElementById("theoryNoteInput");
      if (document.activeElement !== noteInput) {
        noteInput.value = savedEntry.note || "";
      }

      document.getElementById("theoryAccountBadge").textContent = `Account: ${currentUsername}`;
      syncAuthorEditorForm();
    }

    async function loadUserTheoryData() {
      try {
        const res = await fetch(`/theory_data?user=${encodeURIComponent(currentUsername)}`);
        const data = await res.json();
        if (data && data.lessons && typeof data.lessons === "object") {
          userTheorySavedLessons = data.lessons;
        } else {
          userTheorySavedLessons = {};
        }
      } catch (e) {
        userTheorySavedLessons = {};
      }
      selectedHighlightIdsForClear = [];
      renderTheoryContent();
    }

    async function persistTheoryData(statusText = "Saved") {
      const lesson = getCurrentTheoryLesson();
      if (!lesson) return;
      const existing = userTheorySavedLessons[lesson.id] || { highlights: [], note: "" };
      const cleanHls = normalizeHighlights(existing.highlights, lesson);
      const noteText = document.getElementById("theoryNoteInput").value;

      userTheorySavedLessons[lesson.id] = {
        highlights: cleanHls,
        note: noteText,
      };

      try {
        const res = await fetch("/save_theory_data", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            user: currentUsername,
            lesson_id: lesson.id,
            highlights: cleanHls,
            note: noteText,
          })
        });
        const data = await res.json();
        if (data && data.lessons) {
          userTheorySavedLessons = data.lessons;
        }
        document.getElementById("theorySaveStatus").textContent = statusText;
      } catch (e) {
        document.getElementById("theorySaveStatus").textContent = "Save failed";
      }
    }

    async function applyHighlightToSelection() {
      if (isModalBlockingInteraction()) return;
      const lesson = getCurrentTheoryLesson();
      if (!lesson) return;

      const container = document.getElementById("theoryTextContainer");
      const paraEls = container.querySelectorAll("p[data-para-idx]");
      let matched = null;

      for (const pEl of paraEls) {
        const rng = getSelectionRangeInParagraph(pEl);
        if (rng) {
          matched = {
            para_idx: parseInt(pEl.getAttribute("data-para-idx"), 10),
            start: rng.start,
            end: rng.end,
          };
          break;
        }
      }

      if (!matched) {
        showTheoryPopup("Highlight not specified");
        return;
      }

      const existing = userTheorySavedLessons[lesson.id] || { highlights: [], note: "" };
      const currentHls = normalizeHighlights(existing.highlights, lesson);
      const newId = `hl_${matched.para_idx}_${matched.start}_${matched.end}_${Date.now()}`;
      currentHls.push({
        id: newId,
        para_idx: matched.para_idx,
        start: matched.start,
        end: matched.end,
        color: currentHighlighterColor,
      });

      userTheorySavedLessons[lesson.id] = {
        highlights: currentHls,
        note: existing.note || "",
      };

      const sel = window.getSelection();
      if (sel && sel.removeAllRanges) sel.removeAllRanges();

      renderTheoryContent();
      await persistTheoryData("Highlight saved");
    }

    async function clearTheoryHighlights() {
      if (isModalBlockingInteraction()) return;
      const lesson = getCurrentTheoryLesson();
      if (!lesson) return;
      const existing = userTheorySavedLessons[lesson.id] || { highlights: [], note: "" };
      const currentHls = normalizeHighlights(existing.highlights, lesson);

      if (!currentHls.length) {
        selectedHighlightIdsForClear = [];
        return;
      }

      if (selectedHighlightIdsForClear.length > 0) {
        const remaining = currentHls.filter(h => !selectedHighlightIdsForClear.includes(h.id));
        userTheorySavedLessons[lesson.id] = {
          highlights: remaining,
          note: existing.note || "",
        };
        selectedHighlightIdsForClear = [];
        renderTheoryContent();
        await persistTheoryData("Selected highlight cleared");
        return;
      }

      userTheorySavedLessons[lesson.id] = {
        highlights: [],
        note: existing.note || "",
      };
      selectedHighlightIdsForClear = [];
      renderTheoryContent();
      await persistTheoryData("All highlights cleared");
    }

    function openAuthorPinModal() {
      if (isModalBlockingInteraction()) return;
      if (authorModeActive) {
        authorModeActive = false;
        authorDraftNewLesson = false;
        syncAuthorEditorForm();
        return;
      }
      document.getElementById("authorPinInput").value = "";
      document.getElementById("authorPinModal").classList.add("open");
      syncMenuClasses();
      setTimeout(() => document.getElementById("authorPinInput").focus(), 40);
    }

    function closeAuthorPinModal() {
      document.getElementById("authorPinModal").classList.remove("open");
      syncMenuClasses();
    }

    async function submitAuthorPin() {
      const pinVal = document.getElementById("authorPinInput").value.trim();
      if (!pinVal) {
        showTheoryPopup("Enter Author PIN");
        return;
      }
      try {
        const res = await fetch("/verify_author_pin", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ pin: pinVal })
        });
        const data = await res.json();
        if (res.ok && data.authorized) {
          authorVerifiedPin = pinVal;
          authorModeActive = true;
          authorDraftNewLesson = false;
          closeAuthorPinModal();
          syncAuthorEditorForm();
          showTheoryPopup("Author Mode unlocked");
        } else {
          showTheoryPopup(data.message || "Invalid Author PIN");
        }
      } catch (e) {
        showTheoryPopup("Could not verify PIN");
      }
    }

    async function saveAuthorCurriculum() {
      if (!authorModeActive || !authorVerifiedPin) return;
      const topicTitle = document.getElementById("authorTopicTitleInput").value.trim() || "Untitled Topic";
      const lessonTitle = document.getElementById("authorLessonTitleInput").value.trim();
      const storedMoves = document.getElementById("authorStoredMovesInput").value.trim();
      const rawParasText = document.getElementById("authorParagraphsInput").value;

      if (!lessonTitle) {
        showTheoryPopup("Enter a lesson title");
        return;
      }

      const paragraphs = rawParasText
        .split(/\n\s*\n/)
        .map(p => p.trim())
        .filter(Boolean);
      if (!paragraphs.length) {
        const singleLines = rawParasText.split("\n").map(p => p.trim()).filter(Boolean);
        if (singleLines.length) paragraphs.push(...singleLines);
      }
      if (!paragraphs.length) {
        paragraphs.push("Lesson content coming soon.");
      }

      const nextCurr = JSON.parse(JSON.stringify(theoryCurriculum));
      if (!nextCurr[activeTheoryCategory]) {
        nextCurr[activeTheoryCategory] = { title: topicTitle, lessons: [] };
      }
      nextCurr[activeTheoryCategory].title = topicTitle;

      const lessonsArr = nextCurr[activeTheoryCategory].lessons;
      const slugBase = lessonTitle.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "") || "lesson";

      if (authorDraftNewLesson) {
        let candidateId = slugBase;
        let suffix = 2;
        const existingIds = new Set(lessonsArr.map(l => l.id));
        while (existingIds.has(candidateId)) {
          candidateId = `${slugBase}_${suffix}`;
          suffix += 1;
        }
        lessonsArr.push({
          id: candidateId,
          title: lessonTitle,
          stored_moves: storedMoves,
          paragraphs,
        });
        activeTheoryLessonId = candidateId;
        authorDraftNewLesson = false;
      } else {
        const idx = lessonsArr.findIndex(l => l.id === activeTheoryLessonId);
        const updatedObj = {
          id: idx >= 0 ? lessonsArr[idx].id : slugBase,
          title: lessonTitle,
          stored_moves: storedMoves,
          paragraphs,
        };
        if (idx >= 0) {
          lessonsArr[idx] = updatedObj;
        } else {
          lessonsArr.push(updatedObj);
          activeTheoryLessonId = updatedObj.id;
        }
      }

      try {
        const res = await fetch("/save_theory_curriculum", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            pin: authorVerifiedPin,
            curriculum: nextCurr,
          })
        });
        const data = await res.json();
        if (res.ok && data.curriculum) {
          theoryCurriculum = data.curriculum;
          populateTheorySelectors();
          renderTheoryContent();
          showTheoryPopup("Shared curriculum saved");
        } else {
          showTheoryPopup(data.message || "Could not save curriculum");
        }
      } catch (e) {
        showTheoryPopup("Error saving curriculum");
      }
    }

    async function deleteCurrentAuthorLesson() {
      if (!authorModeActive || !authorVerifiedPin) return;
      if (authorDraftNewLesson) {
        authorDraftNewLesson = false;
        syncAuthorEditorForm();
        return;
      }
      const cat = theoryCurriculum[activeTheoryCategory];
      if (!cat || !Array.isArray(cat.lessons) || cat.lessons.length <= 1) {
        showTheoryPopup("Keep at least one lesson in a topic");
        return;
      }
      const nextCurr = JSON.parse(JSON.stringify(theoryCurriculum));
      nextCurr[activeTheoryCategory].lessons = nextCurr[activeTheoryCategory].lessons.filter(
        l => l.id !== activeTheoryLessonId
      );
      activeTheoryLessonId = nextCurr[activeTheoryCategory].lessons[0].id;

      try {
        const res = await fetch("/save_theory_curriculum", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            pin: authorVerifiedPin,
            curriculum: nextCurr,
          })
        });
        const data = await res.json();
        if (res.ok && data.curriculum) {
          theoryCurriculum = data.curriculum;
          populateTheorySelectors();
          renderTheoryContent();
          showTheoryPopup("Lesson deleted");
        }
      } catch (e) {
        showTheoryPopup("Could not delete lesson");
      }
    }

    async function loadTheoryLessonMoves() {
      if (isModalBlockingInteraction()) return;
      const lesson = getCurrentTheoryLesson();
      if (!lesson) return;
      const movesStr = (lesson.stored_moves || "").trim();
      await postAction("/reset");
      if (!movesStr) {
        showTheoryPopup("Board reset to starting position");
        return;
      }
      const pgnText = `[Event "${lesson.title}"]\n[White "Theory"]\n[Black "Line"]\n\n${movesStr}`;
      await postAction("/import_pgn", { pgn: pgnText });
      showTheoryPopup(`Loaded moves: ${lesson.title}`);
    }

    async function enterTheoryMode() {
      if (voiceModeActive) {
        setVoiceMode(false);
      }
      stopAutoPlay();
      clearRematchTimer();
      clearGameOverDelayTimer();
      rematchWaiting = false;
      rematchStatusMessage = "";
      gameResultInfo = null;
      gameOverModalOpen = false;
      pendingPromotionMove = null;
      selectedSq = null;
      markedSquares = [];
      invalidSquareFlash = null;
      previewBoardOverride = null;
      setGameBanner("");
      document.getElementById("gameOverModal").classList.remove("open");
      document.getElementById("promotionModal").classList.remove("open");

      hasEnteredActivity = true;
      lastActivityMode = "theory";
      appScreenMode = "theory";
      menuOverlayOpen = false;
      flipped = false;

      await postAction("/reset");
      await loadTheoryCurriculum();
      await loadUserTheoryData();
      syncMenuClasses();
      render();
    }

    function updateLandingGreeting(name) {
      const clean = (name || "username").trim() || "username";
      const el = document.getElementById("landingGreetingText");
      if (el) {
        el.textContent = `Welcome, ${clean} — what would you like to do?`;
      }
    }

    function showLandingStep(stepName) {
      document.getElementById("landStepMain").style.display = stepName === "main" ? "block" : "none";
      document.getElementById("landStepSide").style.display = stepName === "side" ? "block" : "none";
      document.getElementById("landStepOpponent").style.display = stepName === "opponent" ? "block" : "none";
      document.getElementById("landStepTrain").style.display = stepName === "train" ? "block" : "none";
      document.getElementById("landStepSettings").style.display = stepName === "settings" ? "block" : "none";
    }

    function applySettingsFromInputs() {
      const inputEl = document.getElementById("landUsernameInput");
      const rawName = (inputEl.value || "").trim() || "username";
      currentUsername = rawName;
      inputEl.value = currentUsername;
      localStorage.setItem("chess_studio_username", currentUsername);
      updateLandingGreeting(currentUsername);

      const showEval = document.getElementById("landEvalToggle").checked;
      const evalWrap = document.querySelector(".eval-wrap");
      if (evalWrap) {
        evalWrap.style.display = showEval ? "" : "none";
      }
      document.documentElement.style.setProperty("--eval-col-w", showEval ? "28px" : "0px");
      document.documentElement.style.setProperty("--eval-gap", showEval ? "6px" : "0px");

      landingAutoFlipBlack = document.getElementById("landAutoFlipBlack").checked;
      renderTheoryContent();
    }

    async function startConfiguredGame(side, opponent) {
      if (voiceModeActive) {
        setVoiceMode(false);
      }
      stopAutoPlay();
      clearRematchTimer();
      clearGameOverDelayTimer();
      rematchWaiting = false;
      rematchStatusMessage = "";
      gameResultInfo = null;
      gameOverModalOpen = false;
      pendingPromotionMove = null;
      selectedSq = null;
      markedSquares = [];
      invalidSquareFlash = null;
      previewBoardOverride = null;
      setGameBanner("");
      document.getElementById("gameOverModal").classList.remove("open");
      document.getElementById("promotionModal").classList.remove("open");

      landingChosenSide = side === "black" ? "black" : "white";
      landingChosenOpponent = opponent === "human" ? "human" : "bot";
      hasEnteredActivity = true;
      lastActivityMode = "game";
      appScreenMode = "game";
      menuOverlayOpen = false;

      flipped = landingChosenSide === "black" && landingAutoFlipBlack;
      syncMenuClasses();

      await postAction("/reset");

      if (landingChosenSide === "black" && landingChosenOpponent === "bot" && !gameResultInfo && !state.game_over) {
        await postAction("/stockfish_move");
        checkAutomaticGameOutcome({ showFinalMoveFirst: true });
      }
    }

    async function enterAnalysisWorkspace() {
      stopAutoPlay();
      clearRematchTimer();
      clearGameOverDelayTimer();
      rematchWaiting = false;
      rematchStatusMessage = "";
      gameResultInfo = null;
      gameOverModalOpen = false;
      pendingPromotionMove = null;
      markedSquares = [];
      invalidSquareFlash = null;
      previewBoardOverride = null;
      setGameBanner("");
      document.getElementById("gameOverModal").classList.remove("open");
      document.getElementById("promotionModal").classList.remove("open");

      hasEnteredActivity = true;
      lastActivityMode = "analysis";
      appScreenMode = "analysis";
      menuOverlayOpen = false;
      syncMenuClasses();
      render();
    }

    function getGameOverOutcomeDetails() {
      const board = state.board || {};
      const turn = state.turn || "w";
      const inCheck = Boolean(state.in_check);
      const legalMoves = state.legal_moves || [];
      const fen = state.fen || "";

      if (state.game_over) {
        if (state.result === "1-0") {
          return { result: "1-0", winner: "w", reason: "White wins by checkmate" };
        }
        if (state.result === "0-1") {
          return { result: "0-1", winner: "b", reason: "Black wins by checkmate" };
        }
        if (state.result === "1/2-1/2") {
          return { result: "1/2-1/2", winner: null, reason: "Draw" };
        }
      }

      if (legalMoves.length === 0) {
        if (inCheck) {
          if (turn === "w") {
            return { result: "0-1", winner: "b", reason: "Black wins by checkmate" };
          }
          return { result: "1-0", winner: "w", reason: "White wins by checkmate" };
        }
        return { result: "1/2-1/2", winner: null, reason: "Draw by stalemate" };
      }

      const fenParts = fen.split(/\s+/);
      const halfmoveClock = fenParts.length >= 5 ? parseInt(fenParts[4], 10) : 0;
      if (!Number.isNaN(halfmoveClock) && halfmoveClock >= 100) {
        return { result: "1/2-1/2", winner: null, reason: "Draw by 50-move rule" };
      }

      const pieces = Object.values(board);
      const nonKings = pieces.filter(p => p !== "K" && p !== "k");
      if (nonKings.length === 0) {
        return { result: "1/2-1/2", winner: null, reason: "Draw by insufficient material" };
      }
      if (nonKings.length === 1 && (nonKings[0] === "B" || nonKings[0] === "b" || nonKings[0] === "N" || nonKings[0] === "n")) {
        return { result: "1/2-1/2", winner: null, reason: "Draw by insufficient material" };
      }

      return null;
    }

    function openGameOverModalNow() {
      if (!gameResultInfo) return;
      gameOverModalOpen = true;
      document.getElementById("gameOverTitle").textContent =
        gameResultInfo.winner === "w" ? "White Wins" :
        gameResultInfo.winner === "b" ? "Black Wins" : "Game Drawn";
      document.getElementById("gameOverReason").textContent = `${gameResultInfo.reason} (${gameResultInfo.result})`;
      document.getElementById("rematchStatusText").textContent = rematchStatusMessage;
      document.getElementById("gameOverModal").classList.add("open");
      syncMenuClasses();
    }

    function closeGameOverModalOnly() {
      gameOverModalOpen = false;
      document.getElementById("gameOverModal").classList.remove("open");
      syncMenuClasses();
      renderBoard();
    }

    function checkAutomaticGameOutcome(options = {}) {
      if (appScreenMode !== "game") return false;
      if (gameResultInfo) return true;
      const outcome = getGameOverOutcomeDetails();
      if (!outcome) return false;

      stopAutoPlay();
      gameResultInfo = outcome;
      rematchWaiting = false;
      rematchStatusMessage = "";
      selectedSq = null;
      setGameBanner(`${outcome.reason} (${outcome.result})`);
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

    function cancelPendingRematch() {
      clearRematchTimer();
      rematchWaiting = false;
      rematchStatusMessage = "";
      const stEl = document.getElementById("rematchStatusText");
      if (stEl) stEl.textContent = "";
    }

    function requestRematch() {
      if (!gameResultInfo || rematchWaiting) return;
      rematchWaiting = true;
      rematchStatusMessage = landingChosenOpponent === "human"
        ? "Waiting for opponent's decision..."
        : "Starting rematch...";
      document.getElementById("rematchStatusText").textContent = rematchStatusMessage;

      clearRematchTimer();
      const delay = landingChosenOpponent === "human" ? 1100 : 350;
      rematchDecisionTimer = setTimeout(async () => {
        rematchDecisionTimer = null;
        if (!rematchWaiting || !gameResultInfo) return;

        if (landingChosenOpponent === "human") {
          const accepted = Math.random() < 0.7;
          if (!accepted) {
            rematchWaiting = false;
            rematchStatusMessage = "Opponent declined rematch. Choose New Game or Main Menu.";
            const stEl = document.getElementById("rematchStatusText");
            if (stEl) stEl.textContent = rematchStatusMessage;
            return;
          }
        }

        const sideToPlay = landingChosenSide;
        const oppToPlay = landingChosenOpponent;
        rematchWaiting = false;
        rematchStatusMessage = "";
        gameResultInfo = null;
        gameOverModalOpen = false;
        document.getElementById("gameOverModal").classList.remove("open");
        await startConfiguredGame(sideToPlay, oppToPlay);
      }, delay);
    }

    async function startNewGameFromModal() {
      cancelPendingRematch();
      const sideToPlay = landingChosenSide;
      const oppToPlay = landingChosenOpponent;
      gameResultInfo = null;
      gameOverModalOpen = false;
      document.getElementById("gameOverModal").classList.remove("open");
      await startConfiguredGame(sideToPlay, oppToPlay);
    }

    function returnToMainMenuFromGameOver() {
      cancelPendingRematch();
      stopAutoPlay();
      clearGameOverDelayTimer();
      gameResultInfo = null;
      gameOverModalOpen = false;
      document.getElementById("gameOverModal").classList.remove("open");
      setGameBanner("");
      appScreenMode = "landing";
      menuOverlayOpen = false;
      showLandingStep("main");
      updateLandingGreeting(currentUsername);
      syncMenuClasses();
    }

    function openPromotionModal(fromSq, toSq) {
      pendingPromotionMove = { from: fromSq, to: toSq };
      const isWhite = fromSq.endsWith("7");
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

    function isPromotionMove(fromSq, toSq) {
      const board = state.board || {};
      const piece = board[fromSq];
      if (!piece) return false;
      if (piece === "P" && fromSq.endsWith("7") && toSq.endsWith("8")) return true;
      if (piece === "p" && fromSq.endsWith("2") && toSq.endsWith("1")) return true;
      return false;
    }

    function toggleSection(which) {
      if (which === "white") {
        whiteOpen = !whiteOpen;
        document.getElementById("whiteRepList").classList.toggle("collapsed", !whiteOpen);
        document.getElementById("whiteRepTitle").innerHTML = `${whiteOpen ? "&#9662;" : "&#9656;"} White Repertoires`;
      } else {
        blackOpen = !blackOpen;
        document.getElementById("blackRepList").classList.toggle("collapsed", !blackOpen);
        document.getElementById("blackRepTitle").innerHTML = `${blackOpen ? "&#9662;" : "&#9656;"} Black Repertoires`;
      }
    }

    function getMoveNotationByNodeId(nodeId) {
      const tree = state.move_tree || [];
      const found = tree.find(n => n.id === nodeId);
      if (!found) return null;
      const prefix = found.color === "w" ? `${found.move_num}.` : `${found.move_num}...`;
      return `${prefix} ${found.san}`;
    }

    function getActiveMoveNotation() {
      const idx = state.move_index || 0;
      if (idx <= 0) return null;
      const byId = getMoveNotationByNodeId(state.node_id);
      if (byId) return byId;
      const hist = state.san_history || [];
      const item = hist[idx - 1];
      if (!item) return `Move ${idx}`;
      const prefix = item.color === "w" ? `${item.move_num}.` : `${item.move_num}...`;
      return `${prefix} ${item.san}`;
    }

    function syncNoteBoxUI() {
      const noteInput = document.getElementById("noteInput");
      const noteActionBtn = document.getElementById("noteActionBtn");
      const cancelNoteBtn = document.getElementById("cancelNoteBtn");
      const clearNoteBtn = document.getElementById("clearNoteBtn");
      const moveChip = document.getElementById("noteMoveChip");
      const hasMoveSelected = Boolean(state.node_id) && (state.move_index || 0) > 0;
      const existingNote = (state.current_note || "").trim();
      const moveLabel = getActiveMoveNotation();

      if (moveChip) {
        if (hasMoveSelected && moveLabel) {
          moveChip.textContent = moveLabel;
          moveChip.disabled = false;
          moveChip.title = `Click to jump to ${moveLabel}`;
        } else {
          moveChip.textContent = "No move";
          moveChip.disabled = true;
          moveChip.title = "Select a move to link a note";
        }
      }

      if (!hasMoveSelected) {
        editingNote = false;
        noteInput.value = "";
        noteInput.readOnly = true;
        noteInput.placeholder = "Select a move first to add or view a note...";
        noteActionBtn.textContent = "Add Note";
        noteActionBtn.disabled = true;
        cancelNoteBtn.style.display = "none";
        clearNoteBtn.style.display = "none";
        return;
      }

      noteActionBtn.disabled = false;

      if (editingNote) {
        noteInput.readOnly = false;
        noteInput.placeholder = `Write a note for ${moveLabel}...`;
        noteActionBtn.textContent = "Save Note";
        cancelNoteBtn.style.display = "inline-block";
        clearNoteBtn.style.display = existingNote ? "inline-block" : "none";
        noteInput.focus();
      } else {
        noteInput.readOnly = true;
        noteInput.value = state.current_note || "";
        noteInput.placeholder = existingNote ? "" : `No note on ${moveLabel} yet. Click Add Note.`;
        noteActionBtn.textContent = existingNote ? "Edit Note" : "Add Note";
        cancelNoteBtn.style.display = "none";
        clearNoteBtn.style.display = "none";
      }
    }

    async function handleNoteActionClick() {
      if ((state.move_index || 0) <= 0) return;
      if (!editingNote) {
        editingNote = true;
        syncNoteBoxUI();
        return;
      }
      const text = document.getElementById("noteInput").value;
      editingNote = false;
      await postAction("/save_note", { note: text });
      document.getElementById("noteStatus").textContent = "Saved";
    }

    function cancelNoteEdit() {
      editingNote = false;
      document.getElementById("noteStatus").textContent = "";
      syncNoteBoxUI();
    }

    async function clearCurrentNote() {
      if ((state.move_index || 0) <= 0) return;
      editingNote = false;
      document.getElementById("noteInput").value = "";
      await postAction("/save_note", { note: "" });
      document.getElementById("noteStatus").textContent = "Cleared";
    }

    function renderBoard() {
      const boardEl = document.getElementById("board");
      boardEl.innerHTML = "";

      const ranks = flipped ? [...RANKS].reverse() : RANKS;
      const files = flipped ? [...FILES].reverse() : FILES;
      const bottomRank = ranks[ranks.length - 1];
      const leftFile = files[0];

      const board = previewBoardOverride || state.board || {};
      const lastMove = previewBoardOverride ? [] : (state.last_move || []);
      const activeMarked = appScreenMode === "game" ? [] : markedSquares;
      const activeInvalid = appScreenMode === "game" ? null : invalidSquareFlash;

      let kingOutcomeSq = null;
      let kingOutcomeType = null;
      if (appScreenMode === "game" && gameResultInfo && (gameResultInfo.winner === "w" || gameResultInfo.winner === "b")) {
        const targetKingSymbol = gameResultInfo.winner === "w" ? "K" : "k";
        const loserKingSymbol = gameResultInfo.winner === "w" ? "k" : "K";
        for (const [sqKey, pieceSym] of Object.entries(board)) {
          if (pieceSym === targetKingSymbol) {
            kingOutcomeSq = sqKey;
            kingOutcomeType = "win";
            break;
          }
        }
        if (!kingOutcomeSq) {
          for (const [sqKey, pieceSym] of Object.entries(board)) {
            if (pieceSym === loserKingSymbol) {
              kingOutcomeSq = sqKey;
              kingOutcomeType = "loss";
              break;
            }
          }
        }
      }

      ranks.forEach((r, rIdx) => {
        files.forEach((f, fIdx) => {
          const sq = `${f}${r}`;
          const isLight = (rIdx + fIdx) % 2 === 0;
          const div = document.createElement("div");
          div.className = `sq ${isLight ? "light" : "dark"}`;
          if (lastMove.includes(sq)) div.classList.add("last-move");
          if (activeMarked.includes(sq)) div.classList.add("marked-sq");
          if (activeInvalid === sq) div.classList.add("invalid-sq");
          if (selectedSq === sq && !activeMarked.includes(sq) && activeInvalid !== sq) {
            div.classList.add("selected");
          }

          if (f === leftFile) {
            const rankCoord = document.createElement("span");
            rankCoord.className = "coord-left";
            rankCoord.textContent = r;
            div.appendChild(rankCoord);
          }

          if (r === bottomRank) {
            const fileCoord = document.createElement("span");
            fileCoord.className = "coord-bottom";
            fileCoord.textContent = f;
            div.appendChild(fileCoord);
          }

          const piece = board[sq];
          if (piece) {
            const span = document.createElement("span");
            span.className = "piece";
            span.textContent = GLYPHS[piece] || piece;
            div.appendChild(span);
          }

          if (kingOutcomeSq === sq && kingOutcomeType) {
            const badge = document.createElement("span");
            badge.className = `king-outcome-badge ${kingOutcomeType}`;
            badge.textContent = kingOutcomeType === "win" ? "\u2713" : "\u2717";
            div.appendChild(badge);
          }

          div.onclick = () => handleSquareClick(sq);
          boardEl.appendChild(div);
        });
      });

      syncGameSideRooksState();
    }

    function renderEval() {
      const ev = state.eval || { label: "0.0", white_pct: 50 };
      const pct = Math.max(3, Math.min(97, Number(ev.white_pct ?? 50)));
      document.getElementById("evalWhite").style.height = `${pct}%`;
      document.getElementById("evalLabel").textContent = ev.label || "0.0";
    }

    function makeMoveChip(node) {
      const span = document.createElement("span");
      const isActive = node.id === state.node_id;
      span.className = `move-item${isActive ? " active" : ""}${node.note ? " has-note" : ""}`;
      span.dataset.nodeId = node.id;
      const prefix = node.color === "w" ? `${node.move_num}.` : `${node.move_num}...`;
      span.textContent = `${prefix} ${node.san}`;
      const tipParts = [];
      if (node.explanation) tipParts.push(node.explanation);
      if (node.note) tipParts.push(`Note: ${node.note}`);
      if (tipParts.length) span.title = tipParts.join(" | ");
      span.onclick = (e) => {
        e.stopPropagation();
        editingNote = false;
        postAction("/jump_node", { node_id: node.id });
      };
      return span;
    }

    function renderLineBlock(lineObj, isRootAlternative = false) {
      const container = document.createElement("div");
      const nodes = (lineObj && lineObj.nodes) || [];
      if (!nodes.length) return container;

      if (isRootAlternative) {
        const frame = document.createElement("div");
        frame.className = "branch-frame";
        const first = nodes[0];
        const hdr = document.createElement("div");
        hdr.className = "branch-header";
        hdr.innerHTML = `<span>Branch from start (${first.move_num}. ${first.san})</span>`;
        const promoBtn = document.createElement("button");
        promoBtn.type = "button";
        promoBtn.className = "mini";
        promoBtn.textContent = "Promote";
        promoBtn.title = "Make this branch the main line";
        promoBtn.onclick = (e) => {
          e.stopPropagation();
          postAction("/promote_branch", { node_id: first.id });
        };
        hdr.appendChild(promoBtn);
        frame.appendChild(hdr);

        const movesRow = document.createElement("div");
        movesRow.className = "branch-moves";
        nodes.forEach(n => movesRow.appendChild(makeMoveChip(n)));
        frame.appendChild(movesRow);

        nodes.forEach(n => {
          (n.branches || []).forEach(sub => {
            frame.appendChild(renderLineBlock(sub, false));
          });
        });

        container.appendChild(frame);
        return container;
      }

      if ((lineObj.branch_level || 0) > 0) {
        const frame = document.createElement("div");
        frame.className = "branch-frame";
        const first = nodes[0];
        const hdr = document.createElement("div");
        hdr.className = "branch-header";
        const prefix = first.color === "w" ? `${first.move_num}.` : `${first.move_num}...`;
        hdr.innerHTML = `<span>Branch (${prefix} ${first.san})</span>`;
        const promoBtn = document.createElement("button");
        promoBtn.type = "button";
        promoBtn.className = "mini";
        promoBtn.textContent = "Promote";
        promoBtn.title = "Promote this branch to main line";
        promoBtn.onclick = (e) => {
          e.stopPropagation();
          postAction("/promote_branch", { node_id: first.id });
        };
        hdr.appendChild(promoBtn);
        frame.appendChild(hdr);

        const movesRow = document.createElement("div");
        movesRow.className = "branch-moves";
        nodes.forEach(n => movesRow.appendChild(makeMoveChip(n)));
        frame.appendChild(movesRow);

        nodes.forEach(n => {
          (n.branches || []).forEach(sub => {
            frame.appendChild(renderLineBlock(sub, false));
          });
        });

        container.appendChild(frame);
        return container;
      }

      const pairsRow = document.createElement("div");
      pairsRow.className = "main-pairs";
      let i = 0;
      while (i < nodes.length) {
        const cur = nodes[i];
        const pairBox = document.createElement("span");
        pairBox.className = "move-pair";
        if (cur.color === "w") {
          const numSpan = document.createElement("span");
          numSpan.className = "move-num";
          numSpan.textContent = `${cur.move_num}.`;
          pairBox.appendChild(numSpan);
          pairBox.appendChild(makeMoveChip(cur));
          if (i + 1 < nodes.length && nodes[i + 1].color === "b" && nodes[i + 1].move_num === cur.move_num) {
            pairBox.appendChild(makeMoveChip(nodes[i + 1]));
            i += 2;
          } else {
            i += 1;
          }
        } else {
          const numSpan = document.createElement("span");
          numSpan.className = "move-num";
          numSpan.textContent = `${cur.move_num}...`;
          pairBox.appendChild(numSpan);
          pairBox.appendChild(makeMoveChip(cur));
          i += 1;
        }
        pairsRow.appendChild(pairBox);
      }
      container.appendChild(pairsRow);

      nodes.forEach(n => {
        (n.branches || []).forEach(sub => {
          container.appendChild(renderLineBlock(sub, false));
        });
      });

      return container;
    }

    function renderMoves() {
      const wrap = document.getElementById("movesWrap");
      wrap.innerHTML = "";
      const structured = state.tree_structured;

      if (structured && structured.main_line && (structured.main_line.nodes || []).length > 0) {
        wrap.appendChild(renderLineBlock(structured.main_line, false));
        (structured.root_branches || []).forEach(rb => {
          wrap.appendChild(renderLineBlock(rb, true));
        });
      } else {
        const placeholder = document.createElement("span");
        placeholder.className = "badge";
        placeholder.textContent = "No moves yet — play on the board or import PGN.";
        wrap.appendChild(placeholder);
      }

      const activeChip = wrap.querySelector(".move-item.active");
      if (activeChip) {
        activeChip.scrollIntoView({ block: "nearest", inline: "nearest" });
      }

      const curPly = state.move_index || 0;
      const totPly = state.total_moves || 0;
      document.getElementById("counterLabel").textContent = `Ply ${curPly} / ${totPly}`;
      document.getElementById("startBtn").disabled = curPly <= 0;
      document.getElementById("backBtn").disabled = curPly <= 0;
      document.getElementById("forwardBtn").disabled = !state.move_tree || state.move_tree.length === 0;
      document.getElementById("endBtn").disabled = !state.move_tree || state.move_tree.length === 0;
    }

    function renderPgnCollectionBar() {
      const bar = document.getElementById("pgnCollectionBar");
      const sel = document.getElementById("pgnGameSelect");
      const counter = document.getElementById("pgnCollectionCounter");
      const prevBtn = document.getElementById("prevPgnGameBtn");
      const nextBtn = document.getElementById("nextPgnGameBtn");
      const heading = document.getElementById("pgnCollectionHeading");

      const games = state.pgn_games || [];
      if (!games.length) {
        bar.classList.remove("visible");
        sel.innerHTML = "";
        counter.textContent = "";
        return;
      }

      bar.classList.add("visible");
      const repName = state.active_repertoire && state.active_repertoire.name ? state.active_repertoire.name : "";
      heading.textContent = repName ? `${repName} Games` : "Collection Games";

      const activeIdx = typeof state.current_game_index === "number" && state.current_game_index >= 0
        ? state.current_game_index
        : 0;

      sel.innerHTML = "";
      games.forEach((g, i) => {
        const opt = document.createElement("option");
        opt.value = String(g.index ?? i);
        const title = g.title || g.label || `Game ${i + 1}`;
        opt.textContent = `${i + 1}. ${title}`;
        if ((g.index ?? i) === activeIdx) {
          opt.selected = true;
        }
        sel.appendChild(opt);
      });

      counter.textContent = `Game ${Math.min(activeIdx + 1, games.length)} of ${games.length}`;
      prevBtn.disabled = activeIdx <= 0;
      nextBtn.disabled = activeIdx >= games.length - 1;
    }

    function renderPgn() {
      renderPgnCollectionBar();

      const clickWrap = document.getElementById("pgnClickableMoves");
      clickWrap.innerHTML = "";
      const history = state.san_history || [];
      if (!history.length) {
        const empty = document.createElement("span");
        empty.className = "badge";
        empty.textContent = "PGN moves appear here as you play or import.";
        clickWrap.appendChild(empty);
      } else {
        history.forEach((m) => {
          const chip = document.createElement("span");
          const isCurrent = m.id === state.node_id;
          chip.className = `move-item${isCurrent ? " active" : ""}${m.note ? " has-note" : ""}`;
          const prefix = m.color === "w" ? `${m.move_num}.` : `${m.move_num}...`;
          chip.textContent = `${prefix} ${m.san}`;
          chip.onclick = () => {
            editingNote = false;
            postAction("/jump_node", { node_id: m.id });
          };
          clickWrap.appendChild(chip);
        });
        const activeChip = clickWrap.querySelector(".move-item.active");
        if (activeChip) {
          activeChip.scrollIntoView({ block: "nearest", inline: "nearest" });
        }
      }
    }

    function renderRepertoires() {
      const reps = state.repertoires || { white: [], black: [] };
      const active = state.active_repertoire;
      document.getElementById("activeRepLabel").textContent =
        active ? `${active.side.toUpperCase()}: ${active.name}` : "Nothing selected";

      ["white", "black"].forEach(side => {
        const list = reps[side] || [];
        document.getElementById(`${side}RepCount`).textContent = String(list.length);
        const container = document.getElementById(`${side}RepList`);
        container.innerHTML = "";
        if (!list.length) {
          const empty = document.createElement("div");
          empty.className = "badge";
          empty.textContent = `No ${side} collections saved yet.`;
          container.appendChild(empty);
          return;
        }
        list.forEach(item => {
          const row = document.createElement("div");
          row.className = "rep-item";

          const nameSpan = document.createElement("span");
          nameSpan.className = "rep-name";
          const gCount = item.game_count || 1;
          nameSpan.textContent = `${item.name} (${gCount} game${gCount === 1 ? "" : "s"})`;
          nameSpan.title = `Click to load ${side} collection '${item.name}'`;
          nameSpan.onclick = () => {
            autoRepertoireResponse = true;
            syncAnalysisRookResponseUI();
            postAction("/load_repertoire", { side, name: item.name });
          };

          const delBtn = document.createElement("button");
          delBtn.type = "button";
          delBtn.className = "mini danger";
          delBtn.textContent = "Delete";
          delBtn.onclick = (e) => {
            e.stopPropagation();
            postAction("/delete_repertoire", { side, name: item.name });
          };

          row.appendChild(nameSpan);
          row.appendChild(delBtn);
          container.appendChild(row);
        });
      });
    }

    function render() {
      renderBoard();
      renderEval();
      renderMoves();
      renderPgn();
      renderRepertoires();
      syncNoteBoxUI();
      syncRookShaftLabels();
      if (appScreenMode === "theory") {
        renderTheoryContent();
      }
    }

    async function postAction(url, body = {}, options = {}) {
      if (!options.keepAutoPlay) {
        stopAutoPlay();
      }
      requestInFlight = true;
      let res = null;
      let payload = null;
      try {
        res = await fetch(url, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(Object.assign({ room: roomName() }, body))
        });
        payload = await res.json();
      } finally {
        requestInFlight = false;
      }
      if (!payload) return null;
      state = payload;
      if (typeof state.pgn === "string") {
        lastExportedPgn = state.pgn;
      }
      if (url === "/reset" || url === "/load_repertoire" || url === "/import_pgn") {
        editingNote = false;
        markedSquares = [];
        invalidSquareFlash = null;
        previewBoardOverride = null;
        document.getElementById("noteStatus").textContent = "";
      }
      render();
      return payload;
    }

    async function finalizeMove(moveUci, options = {}) {
      if (isModalBlockingInteraction()) return;
      if (appScreenMode === "game" && (gameResultInfo || state.game_over)) return;

      if (appScreenMode === "game") {
        const mySideChar = landingChosenSide === "black" ? "b" : "w";
        if (state.turn !== mySideChar) {
          return;
        }
        const payload = await postAction("/move", { move: moveUci });
        if (!payload || payload.status === "illegal") {
          return;
        }
        if (checkAutomaticGameOutcome({ showFinalMoveFirst: true })) {
          return;
        }
        if (landingChosenOpponent === "bot" && !gameResultInfo && !state.game_over) {
          await postAction("/stockfish_move");
          checkAutomaticGameOutcome({ showFinalMoveFirst: true });
        }
        return;
      }

      const useRepertoirePractice = autoRepertoireResponse && hasLoadedRepertoireMaterial() && !isFreeEditEnabled();

      if (useRepertoirePractice) {
        const payload = await postAction("/repertoire_move", { move: moveUci, auto_reply: true });
        if (payload && payload.repertoire_ok === false && payload.status === "out_of_repertoire") {
          const targetSq = payload.revert_to || (moveUci && moveUci.length >= 4 ? moveUci.slice(2, 4) : null);
          const fromSq = payload.revert_from || (moveUci && moveUci.length >= 2 ? moveUci.slice(0, 2) : null);

          if (targetSq && fromSq) {
            const tempBoard = Object.assign({}, state.board || {});
            const movingPiece = tempBoard[fromSq];
            if (movingPiece) {
              delete tempBoard[fromSq];
              tempBoard[targetSq] = movingPiece;
            }
            previewBoardOverride = tempBoard;
          }

          revertingInvalidMove = true;
          invalidSquareFlash = targetSq;
          renderBoard();
          showToastMessage("Not in repertoire");

          if (options.fromVoice) {
            speakComputerReply("Not in repertoire");
          }

          setTimeout(() => {
            invalidSquareFlash = null;
            previewBoardOverride = null;
            revertingInvalidMove = false;
            renderBoard();
          }, 520);
        } else if (payload && payload.message) {
          showToastMessage(payload.message);
        }
        return;
      }

      await postAction("/move", { move: moveUci });
    }

    async function handleSquareClick(sq) {
      if (isModalBlockingInteraction() || revertingInvalidMove) return;
      if (appScreenMode === "game" && (gameResultInfo || state.game_over)) return;

      if (appScreenMode === "game") {
        const mySideChar = landingChosenSide === "black" ? "b" : "w";
        if (state.turn !== mySideChar) {
          return;
        }
      }

      const board = state.board || {};
      const piece = board[sq];
      const isWhitePiece = piece && piece === piece.toUpperCase();
      const isBlackPiece = piece && piece === piece.toLowerCase();
      const isTurnPiece = (state.turn === "w" && isWhitePiece) || (state.turn === "b" && isBlackPiece);

      if (!selectedSq) {
        if (isTurnPiece) {
          selectedSq = sq;
          renderBoard();
        }
        return;
      }

      if (selectedSq === sq) {
        selectedSq = null;
        renderBoard();
        return;
      }

      if (isTurnPiece) {
        selectedSq = sq;
        renderBoard();
        return;
      }

      const fromSq = selectedSq;
      selectedSq = null;
      renderBoard();

      if (isPromotionMove(fromSq, sq)) {
        openPromotionModal(fromSq, sq);
        return;
      }

      await finalizeMove(`${fromSq}${sq}`);
    }

    document.querySelectorAll(".promo-btn").forEach(btn => {
      btn.onclick = async () => {
        if (!pendingPromotionMove) return;
        const promo = btn.getAttribute("data-promo") || "q";
        const moveUci = `${pendingPromotionMove.from}${pendingPromotionMove.to}${promo}`;
        closePromotionModal();
        await finalizeMove(moveUci);
      };
    });

    document.getElementById("cancelPromoBtn").onclick = () => {
      closePromotionModal();
    };

    document.getElementById("closeGameOverXBtn").onclick = () => {
      closeGameOverModalOnly();
    };

    document.getElementById("rematchBtn").onclick = () => {
      requestRematch();
    };

    document.getElementById("newGameBtn").onclick = () => {
      startNewGameFromModal();
    };

    document.getElementById("gameOverMainMenuBtn").onclick = () => {
      returnToMainMenuFromGameOver();
    };

    document.getElementById("confirmPrimaryBtn").onclick = async () => {
      const cb = confirmActionCallback;
      closeConfirmModal();
      if (cb) await cb();
    };

    document.getElementById("confirmSecondaryBtn").onclick = async () => {
      const cb = confirmSecondaryCallback;
      closeConfirmModal();
      if (cb) await cb();
    };

    document.getElementById("landPlayGameBtn").onclick = () => {
      showLandingStep("side");
    };

    document.getElementById("landSideWhiteBtn").onclick = () => {
      landingChosenSide = "white";
      document.getElementById("landOpponentTitle").textContent = "Play With (White)";
      showLandingStep("opponent");
    };

    document.getElementById("landSideBlackBtn").onclick = () => {
      landingChosenSide = "black";
      document.getElementById("landOpponentTitle").textContent = "Play With (Black)";
      showLandingStep("opponent");
    };

    document.getElementById("landOppHumanBtn").onclick = () => {
      startConfiguredGame(landingChosenSide, "human");
    };

    document.getElementById("landOppSfBtn").onclick = () => {
      startConfiguredGame(landingChosenSide, "bot");
    };

    document.getElementById("landTrainBtn").onclick = () => {
      showLandingStep("train");
    };

    document.getElementById("landTrainRepBtn").onclick = async () => {
      autoRepertoireResponse = true;
      syncAnalysisRookResponseUI();
      await enterAnalysisWorkspace();
      showToastMessage("Repertoire practice ready — load a repertoire or import PGN");
    };

    document.getElementById("landTrainTheoryBtn").onclick = async () => {
      await enterTheoryMode();
    };

    document.getElementById("landAnalysisBtn").onclick = () => {
      enterAnalysisWorkspace();
    };

    document.getElementById("landSettingsBtn").onclick = () => {
      document.getElementById("landUsernameInput").value = currentUsername;
      document.getElementById("landAutoFlipBlack").checked = landingAutoFlipBlack;
      showLandingStep("settings");
    };

    document.getElementById("landSettingsBackBtn").onclick = () => {
      applySettingsFromInputs();
      showLandingStep("main");
    };

    document.getElementById("landSettingsDoneBtn").onclick = async () => {
      const prevUser = currentUsername;
      applySettingsFromInputs();
      showLandingStep("main");
      if (appScreenMode === "theory" && prevUser !== currentUsername) {
        await loadUserTheoryData();
      }
    };

    document.querySelectorAll("[data-back='main']").forEach(btn => {
      btn.onclick = () => showLandingStep("main");
    });
    document.querySelectorAll("[data-back='side']").forEach(btn => {
      btn.onclick = () => showLandingStep("side");
    });

    document.getElementById("openLandingBtn").onclick = () => {
      openMenuFromCurrentView();
    };

    document.getElementById("theoryMenuBtn").onclick = () => {
      openMenuFromCurrentView();
    };

    document.getElementById("closeMenuXBtn").onclick = () => {
      closeMenuOverlay();
    };

    document.getElementById("gameMainMenuBtn").onclick = () => {
      openMenuFromCurrentView();
    };

    document.getElementById("drawGameBtn").onclick = () => {
      if (!isGameCurrentlyActive()) return;
      openConfirmModal(
        "Offer / Declare Draw",
        "End this game as a draw (1/2 - 1/2)?",
        "Declare Draw",
        () => {
          stopAutoPlay();
          gameResultInfo = { result: "1/2-1/2", winner: null, reason: "Game drawn by agreement" };
          rematchWaiting = false;
          rematchStatusMessage = "";
          selectedSq = null;
          setGameBanner("Game drawn by agreement (1/2-1/2)");
          openGameOverModalNow();
        },
        "Cancel"
      );
    };

    document.getElementById("newGameBarBtn").onclick = () => {
      if (appScreenMode !== "game") return;
      openConfirmModal(
        "Start New Game",
        "Start a fresh game with your current side and opponent settings?",
        "New Game",
        () => startNewGameFromModal(),
        "Cancel"
      );
    };

    document.getElementById("exitGameBtn").onclick = () => {
      if (!isGameCurrentlyActive()) return;
      openConfirmModal(
        "Resign Game",
        "Are you sure you want to resign the current game?",
        "Resign",
        () => {
          stopAutoPlay();
          const resignedSide = landingChosenSide === "black" ? "b" : "w";
          const winnerSide = resignedSide === "w" ? "b" : "w";
          const resCode = winnerSide === "w" ? "1-0" : "0-1";
          const reasonText = resignedSide === "w" ? "White resigned — Black wins" : "Black resigned — White wins";
          gameResultInfo = { result: resCode, winner: winnerSide, reason: reasonText };
          rematchWaiting = false;
          rematchStatusMessage = "";
          selectedSq = null;
          setGameBanner(`${reasonText} (${resCode})`);
          openGameOverModalNow();
        },
        "Cancel"
      );
    };

    document.getElementById("theoryCategorySelect").onchange = (e) => {
      activeTheoryCategory = e.target.value;
      const lessons = (theoryCurriculum[activeTheoryCategory] && theoryCurriculum[activeTheoryCategory].lessons) || [];
      activeTheoryLessonId = lessons.length ? lessons[0].id : "";
      populateTheorySelectors();
      selectedHighlightIdsForClear = [];
      renderTheoryContent();
    };

    document.getElementById("theoryLessonSelect").onchange = (e) => {
      activeTheoryLessonId = e.target.value;
      selectedHighlightIdsForClear = [];
      renderTheoryContent();
    };

    document.getElementById("theoryLoadMovesBtn").onclick = () => {
      loadTheoryLessonMoves();
    };

    document.getElementById("theoryHighlightBtn").onclick = () => {
      document.getElementById("theoryColorDropdown").classList.remove("open");
      applyHighlightToSelection();
    };

    document.getElementById("theoryColorDotBtn").onclick = (e) => {
      e.stopPropagation();
      document.getElementById("theoryColorDropdown").classList.toggle("open");
    };

    document.querySelectorAll(".color-swatch-choice").forEach(swatchBtn => {
      swatchBtn.onclick = async (e) => {
        e.stopPropagation();
        const chosenColor = swatchBtn.getAttribute("data-color") || "#facc15";
        currentHighlighterColor = chosenColor;
        syncHighlighterDotUI();
        document.getElementById("theoryColorDropdown").classList.remove("open");

        const lesson = getCurrentTheoryLesson();
        if (lesson && selectedHighlightIdsForClear.length > 0) {
          const existing = userTheorySavedLessons[lesson.id] || { highlights: [], note: "" };
          const updated = normalizeHighlights(existing.highlights, lesson).map(h =>
            selectedHighlightIdsForClear.includes(h.id) ? Object.assign({}, h, { color: chosenColor }) : h
          );
          userTheorySavedLessons[lesson.id] = { highlights: updated, note: existing.note || "" };
          renderTheoryContent();
          await persistTheoryData("Highlight color updated");
        }
      };
    });

    document.addEventListener("click", (e) => {
      const dd = document.getElementById("theoryColorDropdown");
      const dot = document.getElementById("theoryColorDotBtn");
      if (dd && dd.classList.contains("open")) {
        if (!dd.contains(e.target) && e.target !== dot) {
          dd.classList.remove("open");
        }
      }
    });

    document.getElementById("theoryClearHlBtn").onclick = () => {
      clearTheoryHighlights();
    };

    document.getElementById("theoryFontSizeSelect").onchange = () => {
      renderTheoryContent();
    };

    document.getElementById("theoryTakeNoteBtn").onclick = () => {
      if (isModalBlockingInteraction()) return;
      const drawer = document.getElementById("theoryNoteDrawer");
      const opening = drawer.style.display === "none";
      drawer.style.display = opening ? "block" : "none";
      if (opening) {
        document.getElementById("theoryNoteInput").focus();
      }
    };

    document.getElementById("theoryCloseNoteBtn").onclick = () => {
      document.getElementById("theoryNoteDrawer").style.display = "none";
    };

    document.getElementById("theorySaveNoteBtn").onclick = () => {
      persistTheoryData("Note saved");
    };

    document.getElementById("theoryAuthorToggleBtn").onclick = () => {
      openAuthorPinModal();
    };

    document.getElementById("authorPinSubmitBtn").onclick = () => {
      submitAuthorPin();
    };

    document.getElementById("authorPinCancelBtn").onclick = () => {
      closeAuthorPinModal();
    };

    document.getElementById("authorPinInput").addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        submitAuthorPin();
      }
    });

    document.querySelectorAll(".author-meta-pill[data-meta-field]").forEach(pillEl => {
      pillEl.onclick = (e) => {
        e.stopPropagation();
        const field = pillEl.getAttribute("data-meta-field");
        if (expandedAuthorMetaField === field) {
          setExpandedAuthorMetaField(null);
        } else {
          setExpandedAuthorMetaField(field);
        }
      };
    });

    document.querySelectorAll("[data-close-meta='true']").forEach(btn => {
      btn.onclick = (e) => {
        e.stopPropagation();
        setExpandedAuthorMetaField(null);
      };
    });

    ["authorTopicTitleInput", "authorLessonTitleInput", "authorStoredMovesInput"].forEach(id => {
      const el = document.getElementById(id);
      if (el) {
        el.addEventListener("input", () => updateAuthorMetaPillsDisplay());
        el.addEventListener("keydown", (e) => {
          if (e.key === "Enter") {
            e.preventDefault();
            setExpandedAuthorMetaField(null);
          }
        });
      }
    });

    document.getElementById("authorExpandBtn").onclick = () => {
      authorFullscreen = !authorFullscreen;
      syncAuthorExpandUI();
    };

    document.getElementById("authorNewLessonBtn").onclick = () => {
      authorDraftNewLesson = true;
      syncAuthorEditorForm(true);
    };

    document.getElementById("authorNewTopicBtn").onclick = () => {
      const newKey = `topic_${Date.now().toString().slice(-5)}`;
      activeTheoryCategory = newKey;
      theoryCurriculum[newKey] = {
        title: "New Topic",
        lessons: [
          {
            id: `lesson_${Date.now().toString().slice(-5)}`,
            title: "New Lesson",
            stored_moves: "",
            paragraphs: ["Write your lesson text here."]
          }
        ]
      };
      activeTheoryLessonId = theoryCurriculum[newKey].lessons[0].id;
      authorDraftNewLesson = false;
      populateTheorySelectors();
      renderTheoryContent();
      syncAuthorEditorForm(false);
      setExpandedAuthorMetaField("topic");
    };

    document.getElementById("authorSaveCurriculumBtn").onclick = () => {
      saveAuthorCurriculum();
    };

    document.getElementById("authorDeleteLessonBtn").onclick = () => {
      deleteCurrentAuthorLesson();
    };

    document.getElementById("authorExitBtn").onclick = () => {
      authorModeActive = false;
      authorDraftNewLesson = false;
      authorFullscreen = false;
      syncAuthorEditorForm();
    };

    document.getElementById("theoryResetBoardBtn").onclick = async () => {
      if (isModalBlockingInteraction()) return;
      markedSquares = [];
      await postAction("/reset");
    };

    document.getElementById("theoryFlipBtn").onclick = () => {
      if (isModalBlockingInteraction()) return;
      flipped = !flipped;
      renderBoard();
    };

    document.getElementById("theorySfMoveBtn").onclick = async () => {
      if (isModalBlockingInteraction()) return;
      await postAction("/stockfish_move");
    };

    document.getElementById("flipBtn").onclick = () => {
      if (isModalBlockingInteraction()) return;
      flipped = !flipped;
      renderBoard();
    };

    document.getElementById("resetBtn").onclick = async () => {
      if (isModalBlockingInteraction()) return;
      selectedSq = null;
      markedSquares = [];
      invalidSquareFlash = null;
      previewBoardOverride = null;
      cancelPendingRematch();
      gameResultInfo = null;
      gameOverModalOpen = false;
      document.getElementById("gameOverModal").classList.remove("open");
      setGameBanner("");

      if (appScreenMode === "game") {
        await startNewGameFromModal();
        return;
      }

      if (appScreenMode === "theory") {
        await loadTheoryLessonMoves();
        return;
      }

      await postAction("/reset");
    };

    document.getElementById("deleteMoveBtn").onclick = async () => {
      if (isModalBlockingInteraction()) return;
      if (!state.node_id || (state.move_index || 0) <= 0) return;
      selectedSq = null;
      editingNote = false;
      await postAction("/delete_move", { node_id: state.node_id });
    };

    document.getElementById("editPositionBtn").onclick = () => {
      if (isModalBlockingInteraction()) return;
      openPositionEditor();
    };

    document.getElementById("closePosEditorXBtn").onclick = () => closePositionEditor();
    document.getElementById("posCancelBtn").onclick = () => closePositionEditor();

    document.getElementById("posTurnSelect").onchange = () => {
      renderPosEditGrid();
    };

    document.getElementById("posStartSetupBtn").onclick = () => {
      posDraftBoard = Object.assign({}, START_BOARD_MAP);
      document.getElementById("posTurnSelect").value = "w";
      renderPosEditGrid();
    };

    document.getElementById("posClearBoardBtn").onclick = () => {
      posDraftBoard = {};
      renderPosEditGrid();
    };

    document.querySelectorAll(".pos-piece-btn").forEach(btn => {
      btn.onclick = () => {
        posSelectedTool = btn.getAttribute("data-tool") || "K";
        document.querySelectorAll(".pos-piece-btn").forEach(b => {
          b.classList.toggle("selected-tool", b === btn);
        });
      };
    });

    document.getElementById("posApplyBtn").onclick = async () => {
      const turnVal = document.getElementById("posTurnSelect").value || "w";
      const payload = await postAction("/set_position", {
        board: posDraftBoard,
        turn: turnVal,
      });
      if (payload && payload.status === "position_set") {
        selectedSq = null;
        markedSquares = [];
        closePositionEditor();
        showToastMessage("Custom position applied");
      } else if (payload && payload.message) {
        showToastMessage(payload.message);
      }
    };

    document.getElementById("freeEditToggleBtn").onclick = async () => {
      if (isModalBlockingInteraction()) return;
      const nextMode = !isFreeEditEnabled();
      await postAction("/set_free_edit_mode", { enabled: nextMode });
      showToastMessage(nextMode ? "Mode: Free Edit / Explore" : "Mode: Strict Line");
    };

    document.getElementById("saveGameChangesBtn").onclick = async () => {
      if (isModalBlockingInteraction()) return;
      const payload = await postAction("/save_game_changes");
      if (payload && payload.message) {
        showToastMessage(payload.message);
      }
    };

    document.getElementById("noteMoveChip").onclick = () => {
      if ((state.move_index || 0) <= 0 || !state.node_id) return;
      editingNote = false;
      postAction("/jump_node", { node_id: state.node_id });
    };

    document.getElementById("startBtn").onclick = () => postAction("/jump_start");
    document.getElementById("backBtn").onclick = () => postAction("/step_back");
    document.getElementById("playPauseBtn").onclick = () => toggleAutoPlay();
    document.getElementById("forwardBtn").onclick = () => postAction("/step_forward");
    document.getElementById("endBtn").onclick = () => postAction("/jump_end");

    document.getElementById("noteActionBtn").onclick = () => handleNoteActionClick();
    document.getElementById("cancelNoteBtn").onclick = () => cancelNoteEdit();
    document.getElementById("clearNoteBtn").onclick = () => clearCurrentNote();

    document.getElementById("addToCollectionBtn").onclick = () => openCollectionModal();
    document.getElementById("closeColModalXBtn").onclick = () => closeCollectionModal();
    document.getElementById("colCancelBtn").onclick = () => closeCollectionModal();
    document.getElementById("colPickWhiteBtn").onclick = () => showCollectionStepForSide("white");
    document.getElementById("colPickBlackBtn").onclick = () => showCollectionStepForSide("black");
    document.getElementById("colBackToSideBtn").onclick = () => {
      colModalSide = null;
      document.getElementById("colStepCollection").style.display = "none";
      document.getElementById("colStepSide").style.display = "block";
    };

    document.getElementById("colExistingSelect").onchange = (e) => {
      const picked = (e.target.value || "").trim();
      if (picked) {
        document.getElementById("colNewNameInput").value = picked;
      }
    };

    document.getElementById("colConfirmSaveBtn").onclick = async () => {
      if (!colModalSide) return;
      const typedNewName = document.getElementById("colNewNameInput").value.trim();
      const selectedExisting = (document.getElementById("colExistingSelect").value || "").trim();
      const collectionName = typedNewName || selectedExisting;
      const gameTitle = document.getElementById("colGameTitleInput").value.trim();

      if (!collectionName) {
        showToastMessage("Choose a collection or enter a new collection name");
        return;
      }

      document.getElementById("repNameInput").value = collectionName;
      const sideToSave = colModalSide;
      closeCollectionModal();

      const payload = await postAction("/add_to_collection", {
        side: sideToSave,
        name: collectionName,
        game_title: gameTitle,
      });
      if (payload && payload.message) {
        showToastMessage(payload.message);
      }
    };

    document.getElementById("toggleWhiteRep").onclick = () => toggleSection("white");
    document.getElementById("toggleBlackRep").onclick = () => toggleSection("black");

    document.getElementById("pgnGameSelect").onchange = (e) => {
      const idx = parseInt(e.target.value, 10);
      if (!Number.isNaN(idx)) {
        postAction("/select_pgn_game", { game_index: idx });
      }
    };

    document.getElementById("prevPgnGameBtn").onclick = () => {
      const games = state.pgn_games || [];
      if (!games.length) return;
      const curIdx = typeof state.current_game_index === "number" && state.current_game_index >= 0
        ? state.current_game_index
        : 0;
      if (curIdx > 0) {
        postAction("/select_pgn_game", { game_index: curIdx - 1 });
      }
    };

    document.getElementById("nextPgnGameBtn").onclick = () => {
      const games = state.pgn_games || [];
      if (!games.length) return;
      const curIdx = typeof state.current_game_index === "number" && state.current_game_index >= 0
        ? state.current_game_index
        : 0;
      if (curIdx < games.length - 1) {
        postAction("/select_pgn_game", { game_index: curIdx + 1 });
      }
    };

    document.getElementById("importPgnBtn").onclick = () => {
      document.getElementById("pgnFileInput").click();
    };

    document.getElementById("pgnFileInput").onchange = async (e) => {
      const file = e.target.files && e.target.files[0];
      e.target.value = "";
      if (!file) return;
      const content = await file.text();
      if (!content.trim()) {
        document.getElementById("pgnStatus").textContent = "File is empty";
        return;
      }
      autoRepertoireResponse = true;
      syncAnalysisRookResponseUI();
      const payload = await postAction("/import_pgn", { pgn: content });
      document.getElementById("pgnStatus").textContent = (payload && payload.message) ? payload.message : "Imported";
    };

    document.getElementById("exportPgnBtn").onclick = async () => {
      const payload = await postAction("/export_pgn");
      const pgnText = (payload && payload.pgn) ? payload.pgn : "";
      lastExportedPgn = pgnText;
      if (!pgnText.trim()) {
        document.getElementById("pgnStatus").textContent = "Nothing to export";
        return;
      }
      const blob = new Blob([pgnText], { type: "application/x-chess-pgn;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `chess-studio-${roomName()}.pgn`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      document.getElementById("pgnStatus").textContent = "Downloaded .pgn";
    };

    appScreenMode = "landing";
    menuOverlayOpen = false;
    hasEnteredActivity = false;
    document.getElementById("landUsernameInput").value = currentUsername;
    updateLandingGreeting(currentUsername);
    showLandingStep("main");
    syncHighlighterDotUI();
    syncMenuClasses();
    render();
  </script>
</body>
</html>
"""


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=True, use_reloader=False)