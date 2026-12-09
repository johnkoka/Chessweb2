"""Spaced-repetition review for saved repertoires (Chessable-style).

Every position in a saved line where it is YOUR turn becomes a card.
Correct answers push the card further away (4 hours, 1 day, 3, 7, 14 days, 1, 3, 6 months);
wrong answers bring it back immediately.
"""
import hashlib
import html as _html
import io
import json
import os
import random
import re
import secrets
import time

import chess
import chess.pgn
from flask import jsonify, redirect, request

import db
import mailer

DAY = 86400
HOUR = 3600
PICK_START_PASSES = 5  # passes in a row (gap reaches 2 weeks) before "pick start" appears for a game
FAIL_RETURN_SECONDS = 4 * HOUR  # a failed game comes back for a full replay after 4 hours
# index = level; level 0 = due now. 4 hours, 1 day, 3 days, 1 week, 2 weeks, 1 month, 3 months, 6 months
INTERVAL_SECONDS = [0, 4 * HOUR, DAY, 3 * DAY, 7 * DAY, 14 * DAY, 30 * DAY, 90 * DAY, 180 * DAY]
MAX_PLIES = 400


def _sha(text):
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def _line_text(sans, white_first, move_no):
    out, white = [], white_first
    for i, san in enumerate(sans):
        if white:
            out.append(f"{move_no}. {san}")
        elif i == 0:
            out.append(f"{move_no}... {san}")
        else:
            out.append(san)
        if not white:
            move_no += 1
        white = not white
    return " ".join(out)


def _game_from_entry(g):
    if not isinstance(g, dict):
        return None
    pgn = str(g.get("pgn_text") or "").strip()
    if pgn:
        try:
            game = chess.pgn.read_game(io.StringIO(pgn))
            if game is not None and game.variations:
                return game
        except Exception:
            pass
    moves = g.get("moves") if isinstance(g.get("moves"), list) else []
    if not moves:
        return None
    try:
        game = chess.pgn.Game()
        fen = str(g.get("fen") or "").strip()
        if fen:
            game.setup(fen)
        node = game
        for u in moves:
            node = node.add_variation(chess.Move.from_uci(u))
        return game
    except Exception:
        return None


def _walk(game, color, side, name, cards):
    start = game.board()
    stack = [(game, start, [], "")]
    while stack:
        node, board, sans, last = stack.pop()
        if not node.variations:
            continue
        if board.turn == color:
            fen = board.fen()
            cid = _sha(f"{side}|{name}|{' '.join(fen.split()[:4])}")[:24]
            acc = []
            for c in node.variations:
                try:
                    acc.append({"uci": c.move.uci(), "san": board.san(c.move)})
                except Exception:
                    continue
            if acc:
                if cid in cards:
                    have = {a["uci"] for a in cards[cid]["accepted"]}
                    cards[cid]["accepted"] += [a for a in acc if a["uci"] not in have]
                else:
                    cards[cid] = {
                        "side": side, "collection": name, "fen": fen, "accepted": acc,
                        "line": _line_text(sans, start.turn == chess.WHITE, start.fullmove_number),
                        "last_uci": last,
                    }
        if len(sans) >= MAX_PLIES:
            continue
        for c in node.variations:
            try:
                b2 = board.copy()
                san = b2.san(c.move)
                b2.push(c.move)
            except Exception:
                continue
            stack.append((c, b2, sans + [san], c.move.uci()))


def build_cards(store):
    cards = {}
    for side in ("white", "black"):
        color = chess.WHITE if side == "white" else chess.BLACK
        for name, entry in (store.get(side) or {}).items():
            if not isinstance(entry, dict):
                continue
            games = entry.get("games") if isinstance(entry.get("games"), list) and entry["games"] else [entry]
            for g in games:
                game = _game_from_entry(g)
                if game is not None:
                    _walk(game, color, side, name, cards)
    return cards


def _title_of(g, name, idx):
    t = " ".join(str(g.get("title") or g.get("label") or "").split()) if isinstance(g, dict) else ""
    return t or f"{name} \u2014 Game {idx + 1}"


def _collect_lines(game, color, side, name, title, gi, out, cap=40):
    gkey = _sha(f"{side}|{name}|{gi}|{title}")[:20]
    """Every root-to-leaf path of one game becomes a line."""
    start = game.board()
    paths = []
    stack = [(game, start, [])]
    while stack and len(paths) < cap:
        node, board, plies = stack.pop()
        if not node.variations or len(plies) >= MAX_PLIES:
            if plies:
                paths.append(plies)
            continue
        for c in node.variations:
            try:
                b2 = board.copy()
                san = b2.san(c.move)
                cid = ""
                if board.turn == color:
                    cid = _sha(f"{side}|{name}|{' '.join(board.fen().split()[:4])}")[:24]
                b2.push(c.move)
            except Exception:
                continue
            stack.append((c, b2, plies + [{"u": c.move.uci(), "s": san, "c": cid}]))
    paths.reverse()
    kept = [p for p in paths if any(x["c"] for x in p)]
    for k, plies in enumerate(kept):
        label = title if len(kept) == 1 else f"{title} \u00b7 line {k + 1}"
        out.append({
            "line_id": _sha(f"{side}|{name}|{gi}|{k}")[:24], "side": side, "collection": name, "title": label,
            "gkey": gkey, "k": k, "gtitle": title,
            "cards": [x["c"] for x in plies if x["c"]],
            "data": {"start_fen": start.fen(), "plies": plies},
        })


def build_lines(store):
    out = []
    for side in ("white", "black"):
        color = chess.WHITE if side == "white" else chess.BLACK
        for name, entry in (store.get(side) or {}).items():
            if not isinstance(entry, dict):
                continue
            games = entry.get("games") if isinstance(entry.get("games"), list) and entry["games"] else [entry]
            for gi, g in enumerate(games):
                game = _game_from_entry(g)
                if game is not None:
                    _collect_lines(game, color, side, name, _title_of(g, name, gi), gi, out)
    return out


def pick_active(user, lines, now, limit=1):
    """Choose THE one game to show right now (or none).
    1. A failed game that has rested 4 hours comes first. While a failed game is still resting, nothing else shows.
    2. Then games you passed before whose time is due, the one practised longest ago first.
    3. Then one brand-new game, but only 24 hours after the last game was played (taking turns between collections).
    Returns (active_lines, []); details for the "next review" message are left in pick_active.info."""
    day = lambda t: (t + 11 * 3600) // DAY
    today = day(now)
    states = db.get_game_states(user)
    games, order = {}, []
    for l in lines:
        if l["gkey"] not in games:
            order.append(l["gkey"])
        games.setdefault(l["gkey"], []).append(l)
    failed_ready, due_old, fresh = [], [], []
    resting_until, last_first, last_coll, last_act = None, 0, None, 0
    for idx, gk in enumerate(order):
        ls = games[gk]
        ls.sort(key=lambda l: l["k"])
        stt = states.get(gk) or {}
        first = int(stt.get("first_ts") or 0)
        last_act = max(last_act, first, int(stt.get("last_turn") or 0))
        if first > last_first:
            last_first, last_coll = first, ls[0]["collection"]
        cur = next((l for l in ls if l["due"]), None)  # the game's first line with moves due
        if stt.get("failed"):
            ready_at = stt.get("last_turn", 0) + FAIL_RETURN_SECONDS
            if now < ready_at:
                resting_until = ready_at if resting_until is None else min(resting_until, ready_at)
            elif cur:
                c = dict(cur); c["failed"] = True; c["nlines"] = len(ls)
                failed_ready.append((stt.get("last_turn", 0), c))
            continue
        if not cur:
            continue
        started = any(l.get("started") for l in ls) or bool(stt.get("last_turn")) or bool(first)
        c = dict(cur); c["failed"] = False; c["nlines"] = len(ls)
        if started:
            due_old.append((stt.get("last_turn", 0), _sha(f"{user}|{today}|{gk}"), c))
        else:
            fresh.append((idx, c))
    info = {"resting_until": resting_until, "new_wait_until": None}
    pick_active.info = info
    if failed_ready:
        failed_ready.sort(key=lambda t: t[0])
        return [failed_ready[0][1]], []
    if resting_until is not None:
        return [], []
    if due_old:
        due_old.sort(key=lambda t: (t[0], t[1]))
        return [due_old[0][2]], []
    if fresh:
        if now - last_act < DAY:  # a game was played in the last 24 hours: a new one waits
            info["new_wait_until"] = last_act + DAY
            return [], []
        fresh.sort(key=lambda t: (t[1]["collection"] == last_coll, t[0]))
        return [fresh[0][1]], []
    return [], []


def active_lines(user, now):
    lines = db.review_lines_with_due(user, now)
    act, alts = pick_active(user, lines, now, 1)  # one game at a time
    ids = {l["line_id"] for l in act}
    for l in lines:
        l["active"] = l["line_id"] in ids
    active_lines.alts = []
    return lines, act


def sync_cards(username):
    store = db.load_repertoire_store(username)
    digest = _sha("v2|" + json.dumps(store, sort_keys=True, ensure_ascii=False))
    if db.get_review_digest(username) == digest:
        return
    db.review_sync(username, build_cards(store), int(time.time()))
    db.review_replace_lines(username, build_lines(store))
    db.set_review_digest(username, digest)


def schedule(level, correct, now):
    """Returns (new_level, due_ts)."""
    if correct:
        new = min(max(level + 1, 2), len(INTERVAL_SECONDS) - 1)  # a first pass goes straight to 1 day
        return new, now + INTERVAL_SECONDS[new]
    return max(0, level - 2), now




def register(app, current_user, require_auth_api):
    @app.route("/review")
    def review_page():
        if not current_user():
            return redirect("/")
        return REVIEW_HTML

    @app.route("/review/summary")
    @require_auth_api
    def review_summary():
        user, now = current_user(), int(time.time())
        sync_cards(user)
        cards = db.review_summary(user, now)
        lines, act = active_lines(user, now)
        info = getattr(pick_active, "info", {}) or {}
        nxt = act[0] if act else None
        next_in = None
        if not nxt:
            cands = []
            if info.get("resting_until"):
                cands.append(info["resting_until"] - now)
            elif cards["next_due_ts"]:
                cands.append(cards["next_due_ts"] - now)
            if info.get("new_wait_until"):
                cands.append(info["new_wait_until"] - now)
            cands = [c for c in cands if c > 0]
            next_in = min(cands) if cands else None
        return jsonify({
            "status": "ok",
            "total": len({l["gkey"] for l in lines}),
            "active": ({"side": nxt["side"], "collection": nxt["collection"], "line_id": nxt["line_id"],
                        "game": nxt.get("gtitle") or nxt["title"], "lines": nxt.get("nlines", 1),
                        "failed": bool(nxt.get("failed"))} if nxt else None),
            "next_in": next_in,
            "resting": bool(info.get("resting_until")),
        })

    @app.route("/review/line", methods=["POST"])
    @require_auth_api
    def review_line():
        user, now = current_user(), int(time.time())
        data = request.get_json(silent=True) or {}
        line = db.review_get_line(user, str(data.get("line_id") or ""))
        if not line:
            return jsonify({"status": "error", "message": "Line not found."}), 404
        gst = db.get_game_states(user).get(line["gkey"]) or {}
        force = bool(gst.get("failed"))
        due = db.review_due_card_ids(user, now)
        plies = [dict(p, d=bool(p["c"] and p["c"] in due)) for p in line["data"]["plies"]]
        try:  # legal moves at each of the student's turns, so the browser can reject illegal drops instantly
            board = chess.Board(line["data"]["start_fen"])
            for p in plies:
                if p.get("c"):
                    p["l"] = " ".join(sorted({m.uci()[:4] for m in board.legal_moves}))
                board.push_uci(p["u"])
        except Exception:
            pass
        return jsonify({"status": "ok", "line_id": data.get("line_id"), "force": force, "title": line["title"], "collection": line["collection"],
                        "side": line["side"], "start_fen": line["data"]["start_fen"], "plies": plies})

    @app.route("/review/line_done", methods=["POST"])
    @require_auth_api
    def review_line_done():
        user, now = current_user(), int(time.time())
        data = request.get_json(silent=True) or {}
        line = db.review_get_line(user, str(data.get("line_id") or ""))
        if not line:
            return jsonify({"status": "error"}), 404
        cur = db.get_game_states(user).get(line["gkey"]) or {"stage": 0}
        passed = bool(data.get("passed"))
        try:
            wrong = max(0, int(data.get("wrong") or 0))
        except (TypeError, ValueError):
            wrong = 1
        fail_days = 1
        streak = (cur.get("streak", 0) + 1) if passed else 0
        db.set_game_state(user, line["gkey"], 0, now, 0 if passed else 1, fail_days, streak)
        nxt = db.game_next_due(user, line["gkey"], now) if passed else None
        return jsonify({"status": "ok", "next_in": nxt if nxt and nxt > 0 else None})

    @app.route("/review/game", methods=["POST"])
    @require_auth_api
    def review_game():
        """The lines to practise in one sitting for the game that this line belongs to:
        the main line first, then every side line. A game you failed last time is replayed in full."""
        user, now = current_user(), int(time.time())
        data = request.get_json(silent=True) or {}
        line = db.review_get_line(user, str(data.get("line_id") or ""))
        if not line:
            return jsonify({"status": "error", "message": "Game not found."}), 404
        gst = db.get_game_states(user).get(line["gkey"]) or {}
        failed = bool(gst.get("failed"))
        allv = [l for l in db.review_lines_with_due(user, now) if l["gkey"] == line["gkey"]]
        allv.sort(key=lambda l: l["k"])
        if not gst.get("last_turn") and not any(l["started"] for l in allv):
            db.touch_game(user, line["gkey"], now)  # a brand-new game: note the day it was introduced
        chosen = [l for l in allv if failed or l["due"]] or allv[:1]
        random.shuffle(chosen)  # main line and side lines come up in a different order each time
        return jsonify({"status": "ok", "title": (allv[0]["gtitle"] if allv else line["title"]),
                        "failed": failed, "side": line["side"], "collection": line["collection"],
                        "lines": [l["line_id"] for l in chosen]})

    @app.route("/review/answer", methods=["POST"])
    @require_auth_api
    def review_answer():
        data = request.get_json(silent=True) or {}
        user, now = current_user(), int(time.time())
        card = db.review_get(user, str(data.get("card_id") or ""))
        if not card:
            return jsonify({"status": "error", "message": "Card not found."}), 404
        full = str(data.get("uci") or "").strip().lower()[:5]
        guess = full[:4]
        try:  # a move that is not even legal is not a mistake: the piece just goes back
            board = chess.Board(card["fen"])
            legal = {m.uci()[:4] for m in board.legal_moves}
            if len(guess) != 4 or guess not in legal:
                return jsonify({"status": "ok", "illegal": True})
        except Exception:
            pass
        hit = next((a for a in card["accepted"] if a["uci"][:4] == guess), None)
        if hit and card["due_ts"] > now:
            return jsonify({"status": "ok", "correct": True})  # not due yet: right, but no new schedule
        level, due = schedule(card["level"], bool(hit), now)
        db.review_update(user, card["card_id"], level, due, 1 if hit else 0, 0 if hit else 1, now)
        return jsonify({"status": "ok", "correct": bool(hit)})

    # ------------------------------------------------------------ email reminders
    EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,}$")

    def _settings_json(r):
        p = db.get_prefs(current_user())
        return {"status": "ok", "email": r["email"] if r else "", "verified": bool(r and r["verified"]),
                "enabled": bool(r and r["enabled"]), "email_ready": mailer.is_configured(),
                "send_hour": p["send_hour"], "send_days": p["send_days"], "tz": p["tz"]}

    def _page(msg):
        return ("<!DOCTYPE html><meta name=viewport content='width=device-width,initial-scale=1'>"
                "<body style='font-family:system-ui;max-width:480px;margin:40px auto;padding:0 16px'>"
                f"<p>{_html.escape(msg)}</p><p><a href='/review'>Go to review</a></p></body>")

    @app.route("/review/settings", methods=["GET", "POST"])
    @require_auth_api
    def review_settings():
        user, now = current_user(), int(time.time())
        r = db.get_reminder(user)
        if request.method == "GET":
            return jsonify(_settings_json(r))
        data = request.get_json(silent=True) or {}
        try:
            hour = int(data.get("send_hour", 8))
            days = "".join(sorted({c for c in str(data.get("send_days", "0123456")) if c in "0123456"})) or "0123456"
            tz = str(data.get("tz") or "UTC")[:60]
            off = max(-840, min(840, int(data.get("tz_offset", 0))))
            if not 0 <= hour <= 23:
                raise ValueError
        except (TypeError, ValueError):
            return jsonify({"status": "error", "message": "Choose an hour from 0 to 23."}), 400
        db.set_send_prefs(user, hour, days, tz, off)
        email = str(data.get("email") or "").strip().lower()
        enabled = bool(data.get("enabled"))
        if email and not EMAIL_RE.match(email):
            return jsonify({"status": "error", "message": "That email address doesn't look right."}), 400
        r = r or {"username": user, "email": "", "verified": False, "enabled": False,
                  "token": secrets.token_urlsafe(24), "confirm_token": "", "last_confirm_ts": 0, "last_sent_ts": 0}
        note = ""
        if email != r["email"]:
            if email and now - r["last_confirm_ts"] < 3600:
                return jsonify({"status": "error", "message": "Please wait an hour before changing the email again."}), 429
            r.update(email=email, verified=False, confirm_token=secrets.token_urlsafe(24) if email else "")
            if email:
                base = (os.environ.get('APP_BASE_URL') or request.host_url).rstrip('/')
                link = f"{base}/review/confirm?u={user}&t={r['confirm_token']}"
                ok, err = mailer.send_email(
                    email, "Confirm your review reminders",
                    f"<p>Confirm that you want daily review reminders:</p><p><a href='{link}'>Yes, send me reminders</a></p>"
                    "<p>If this wasn't you, ignore this email.</p>",
                    f"Confirm your review reminders: {link}\nIf this wasn't you, ignore this email.")
                r["last_confirm_ts"] = now
                note = "We sent you a confirmation email. Click the link in it." if ok else (err or "Could not send the email.")
        r["enabled"] = enabled and bool(email)
        db.save_reminder(r)
        out = _settings_json(r)
        out["note"] = note
        return jsonify(out)

    @app.route("/review/confirm")
    def review_confirm():
        r = db.get_reminder(str(request.args.get("u") or ""))
        t = str(request.args.get("t") or "")
        if not r or not r["confirm_token"] or not secrets.compare_digest(r["confirm_token"], t):
            return _page("This confirmation link isn't valid any more."), 400
        r.update(verified=True, enabled=True, confirm_token="")
        db.save_reminder(r)
        return _page("Thanks! Daily reminders are switched on.")

    @app.route("/review/unsubscribe")
    def review_unsubscribe():
        r = db.get_reminder(str(request.args.get("u") or ""))
        t = str(request.args.get("t") or "")
        if not r or not secrets.compare_digest(r["token"], t):
            return _page("This link isn't valid."), 400
        r["enabled"] = False
        db.save_reminder(r)
        return _page("You won't get reminder emails any more.")



REVIEW_HTML = r"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Review</title>
<style>button:disabled{opacity:.35}
:root{--bg:#14161a;--fg:#e8e8e8;--card:#1e2127;--light:#eeeed2;--dark:#769656;--accent:#4c8bf5}
@media (prefers-color-scheme:light){:root{--bg:#f4f4f6;--fg:#1a1a1a;--card:#fff}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font-family:system-ui,sans-serif}
.wrap{max-width:560px;margin:0 auto;padding:12px}
.top{display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:10px}
a.back,button.link{color:var(--accent);text-decoration:none;background:none;border:0;padding:0;font:inherit;cursor:pointer}
button{font:inherit;padding:10px 14px;border-radius:10px;border:1px solid #888;background:var(--card);color:var(--fg);cursor:pointer}
button.primary{background:var(--accent);border-color:var(--accent);color:#fff}
.row{display:flex;justify-content:space-between;align-items:center;gap:8px;width:100%;text-align:left;margin:6px 0}
.row small{opacity:.7}.pill{background:var(--accent);color:#fff;border-radius:999px;padding:2px 10px;font-size:.85rem;white-space:nowrap}.pill.none{background:#666}
#board{display:grid;grid-template-columns:repeat(8,minmax(0,1fr));grid-template-rows:repeat(8,minmax(0,1fr));width:100%;aspect-ratio:1;border-radius:6px;overflow:hidden;user-select:none;touch-action:manipulation}
.sq{display:flex;align-items:center;justify-content:center;font-size:min(9vw,50px);line-height:1;cursor:pointer;position:relative;min-width:0;min-height:0;overflow:hidden;aspect-ratio:1}.sq span{display:block;line-height:1;pointer-events:none}
.co{position:absolute;font:700 min(2.6vw,12px)/1 system-ui,sans-serif;font-style:normal;pointer-events:none;z-index:1}.co.r{top:3px;left:4px}.co.f{bottom:3px;right:4px}.sq.l .co{color:var(--dark)}.sq.d .co{color:var(--light)}
.sq.l{background:var(--light)}.sq.d{background:var(--dark)}
.hintdot{position:absolute;left:50%;top:50%;width:30%;height:30%;transform:translate(-50%,-50%);border-radius:50%;background:rgba(20,20,20,.3);pointer-events:none;z-index:4}.hintdot.occ{width:88%;height:88%;background:transparent;border:5px solid rgba(20,20,20,.3);box-sizing:border-box}.sq.sel{box-shadow:inset 0 0 0 4px #f6c90e}.sq.ok{background-image:linear-gradient(rgba(255,235,59,.35),rgba(255,235,59,.35)) !important}.sq.alt{background:#4aa3ff !important;background-image:none !important}.sq.bad{background:#e74c3c !important;background-image:none !important}#board{position:relative}#board svg.arrows{position:absolute;inset:0;width:100%;height:100%;pointer-events:none}.sq.last{background-image:linear-gradient(rgba(255,235,59,.35),rgba(255,235,59,.35))}
.pw{color:#fff;text-shadow:0 0 2px #000,0 0 2px #000,0 0 3px #000}.pb{color:#111;text-shadow:0 0 1px #fff}
#moves{margin:10px 0 4px;min-height:1.4em}#msg{min-height:1.6em;font-weight:600;margin:6px 0}
.good{color:#2ecc71}.err{color:#e74c3c}.muted{opacity:.7}h2{margin:6px 0 10px;font-size:1.15rem}
input[type=email]{width:100%;padding:8px;border-radius:8px;border:1px solid #888;background:var(--card);color:var(--fg)}
</style></head><body><div class="wrap">

<div id="home">
 <div class="top"><a class="back" href="/">&larr; Board</a><span id="hsum" class="muted"></span></div>
 <h2>Today</h2><div id="today"></div>
 <details style="margin-top:14px"><summary>&#128231; Email reminders</summary>
  <div style="padding:8px 0"><input id="em" type="email" placeholder="you@example.com">
  <label style="display:block;margin:8px 0"><input id="en" type="checkbox"> Email me a daily reminder when a game is due</label>
  <div class="muted" style="margin:8px 0">Send at <select id="sh"></select> <small id="tzn"></small></div>
  <div class="muted" style="margin:8px 0" id="sd"></div>
  <button id="sv" class="primary">Save</button> <span id="rs" class="muted"></span></div></details>
</div>

<div id="play" style="display:none">
 <div class="top"><button class="link" id="pback">&larr; Back</button><span id="ptitle" class="muted" style="flex:1;text-align:center"></span></div>
 <div id="bw" style="position:relative"><div id="board"></div>
  <div id="ovl" style="display:none;position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);width:72%;flex-direction:column;gap:8px;padding:14px;border-radius:12px;background:rgba(0,0,0,.86);z-index:5;text-align:center">
   <div id="ovtxt" style="color:#fff;line-height:1.35"></div>
   <button id="nextLine" class="primary" style="display:none;width:100%">Next line</button>
   <button id="done" class="primary" style="display:none;width:100%">Done</button>
  </div></div>
 <div id="moves" class="muted"></div><div id="msg"></div>
</div>

</div>
<script>
const G={"p":"♟","n":"♞","b":"♝","r":"♜","q":"♛","k":"♚"};
const $=id=>document.getElementById(id), sleep=ms=>new Promise(r=>setTimeout(r,ms));
const post=(u,b)=>fetch(u,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(b||{})}).then(r=>{if(r.status==401){location.href="/";throw 0}return r.json()});
const get=u=>fetch(u).then(r=>{if(r.status==401){location.href="/";throw 0}return r.json()});
const show=v=>{["home","play"].forEach(x=>$(x).style.display=x==v?"block":"none")};
let L=null,i=0,pos={},flip=false,sel=null,locked=true,last=[],sans=[],token=0,startFull=1,startWhite=true,over=false;
let queue=[],session=false,sBad=0,sFirst="",sTotal=0,asked=new Set(),gTitle="";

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
    if (st && st.drag) { try { boardEl.releasePointerCapture(st.id); } catch (e) {} }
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

function hintsEnabled(){try{return localStorage.getItem("cw_hints")==="1"}catch(e){return false}}
function clearHintDots(){document.querySelectorAll("#board .hintdot").forEach(n=>n.remove())}
function showHintDots(sq){clearHintDots();if(!hintsEnabled()||!L||locked||over)return;const p=L.plies[i];if(!p||!p.l)return;
 p.l.split(" ").filter(m=>m.slice(0,2)==sq).forEach(m=>{const to=m.slice(2,4),el=document.querySelector('#board .sq[data-sq="'+to+'"]');if(!el)return;
  const d=document.createElement("span");d.className="hintdot"+(el.querySelector(".pw,.pb")?" occ":"");el.appendChild(d)})}
enableBoardDrag($("board"),".pw,.pb",sq=>!locked&&!over&&!!L&&mine(pos[sq]),(from,to)=>{if(locked||over||!L)return;sel=from;click(to)},sq=>showHintDots(sq),()=>clearHintDots());
function parse(fen){const m={};fen.split(" ")[0].split("/").forEach((row,k)=>{let f=0;for(const ch of row){if(/\d/.test(ch))f+=+ch;else{m["abcdefgh"[f]+(8-k)]=ch;f++}}});return m}
let quiet=false;
function applyUci(u){const f=u.slice(0,2),t=u.slice(2,4),p=pos[f];if(!p)return;let cap=!!pos[t];
 if(p.toLowerCase()=="p"&&f[0]!=t[0]&&!pos[t]){delete pos[t[0]+f[1]];cap=true}
 if(p.toLowerCase()=="k"&&Math.abs(f.charCodeAt(0)-t.charCodeAt(0))==2){const r=f[1];if(t[0]=="g"){pos["f"+r]=pos["h"+r];delete pos["h"+r]}else{pos["d"+r]=pos["a"+r];delete pos["a"+r]}}
 delete pos[f];pos[t]=u.length>4?(p==p.toUpperCase()?u[4].toUpperCase():u[4].toLowerCase()):p;last=[f,t];if(!quiet)playSound(cap?"capture":"move")}
function draw(){const b=$("board");b.innerHTML="";
 for(let r=0;r<8;r++)for(let c=0;c<8;c++){const f=flip?7-c:c,rk=flip?r+1:8-r,sq="abcdefgh"[f]+rk;
  const d=document.createElement("div");d.className="sq "+(((f+rk)%2)?"d":"l");d.dataset.sq=sq;
  if(sq==sel)d.classList.add("sel");if(last.includes(sq))d.classList.add("last");
  if(c==0){const n=document.createElement("i");n.className="co r";n.textContent=rk;d.appendChild(n)}
  if(r==7){const n=document.createElement("i");n.className="co f";n.textContent="abcdefgh"[f];d.appendChild(n)}
  const p=pos[sq];if(p){const s=document.createElement("span");s.textContent=G[p.toLowerCase()];s.className=p==p.toUpperCase()?"pw":"pb";d.appendChild(s)}
  d.onclick=()=>click(sq);b.appendChild(d)}
 if(sel)showHintDots(sel)}
function movesText(){let n=startFull,w=startWhite,o=[];sans.forEach((s,k)=>{if(w)o.push(n+". "+s);else{o.push(k==0?n+"... "+s:s);n++}w=!w});return o.join(" ")}
function refresh(){$("moves").textContent=movesText();draw()}
function box(txt,btn){$("ovtxt").innerHTML=txt;$("nextLine").style.display=btn=="next"?"block":"none";$("done").style.display=btn=="done"?"block":"none";$("ovl").style.display="flex"}
function boxOff(){$("ovl").style.display="none"}
const mine=p=>p&&((L.side=="white")==(p==p.toUpperCase()));
const fmt=s=>s<3600?"less than an hour":(s<172800?Math.round(s/3600)+" hours":Math.round(s/86400)+" days");
const esc=t=>String(t).replace(/&/g,"&amp;").replace(/</g,"&lt;");

let cdTimer=null;
const clock=s=>{s=Math.max(0,Math.floor(s));const h=Math.floor(s/3600),m=Math.floor(s%3600/60),x=s%60;return h+":"+String(m).padStart(2,"0")+":"+String(x).padStart(2,"0")};
async function loadHome(){token++;show("home");if(cdTimer){clearInterval(cdTimer);cdTimer=null}const s=await get("/review/summary");const el=$("today");el.innerHTML="";
 $("hsum").textContent="";
 if(!s.total){el.innerHTML='<p class="muted">No games yet. Save a White or Black collection on the board first, then come back.</p>';return}
 const a=s.active;
 if(!a){el.innerHTML='<p class="muted">'+(s.resting?"You failed. You can try again in":"Nothing due right now. Next game in")+'</p>'+(s.next_in?'<div id="cd" style="font-size:2rem;font-weight:700;font-variant-numeric:tabular-nums"></div>':'');
  if(s.next_in){const end=Date.now()+s.next_in*1000,tick=()=>{const left=(end-Date.now())/1000;if(left<=0){clearInterval(cdTimer);cdTimer=null;loadHome();return}$("cd").textContent=clock(left)};tick();cdTimer=setInterval(tick,1000)}
  return}
 const c=document.createElement("div");c.style.cssText="background:var(--card);border:1px solid #888;border-radius:12px;padding:14px";
 c.innerHTML='<div class="muted" style="font-size:.85rem">'+esc(a.collection)+' ('+a.side+')</div><div style="font-size:1.15rem;font-weight:600;margin:4px 0">'+esc(a.game)+'</div><div class="muted" style="margin-bottom:10px">'+a.lines+(a.lines==1?" line":" lines")+(a.failed?" • full replay":"")+'</div>';
 const b=document.createElement("button");b.className="primary";b.style.width="100%";b.textContent=a.failed?"Try again":"Start";b.onclick=()=>startGame(a.line_id);c.appendChild(b);el.appendChild(c)}

async function startGame(id){const r=await post("/review/game",{line_id:id});if(r.status!="ok"||!r.lines.length)return;
 queue=r.lines.slice();sTotal=queue.length;sFirst=queue[0];session=true;sBad=0;asked=new Set();gTitle=r.title;playNext()}
function playNext(){const id=queue.shift();startLine(id)}
async function startLine(id){
 const my=++token;L=await post("/review/line",{line_id:id});
 if(L.status!="ok")return;show("play");over=false;boxOff();
 $("ptitle").textContent=gTitle+(sTotal>1?" • line "+(sTotal-queue.length)+" of "+sTotal:"");
 pos=parse(L.start_fen);flip=L.side=="black";i=0;sans=[];last=[];sel=null;
 const f=L.start_fen.split(" ");startWhite=f[1]!="b";startFull=parseInt(f[5]||"1")||1;
 $("msg").textContent="";refresh();step(my)}
async function step(my){
 while(my==token){
  if(i>=L.plies.length)return finish(my);
  const p=L.plies[i];
  if(p.c){locked=false;$("msg").textContent="Your move";refresh();return}
  locked=true;await sleep(1000);if(my!=token)return;
  applyUci(p.u);sans.push(p.s);i++;$("msg").textContent="";refresh()}}
async function click(sq){if(locked||over||!L)return;const p=L.plies[i];
 if(!sel){if(mine(pos[sq])){sel=sq;refresh()}return}
 if(sq==sel){sel=null;refresh();return}
 if(mine(pos[sq])){sel=sq;refresh();return}
 const from=sel,pc=pos[from];sel=null;
 let uci=from+sq;if(pc&&pc.toLowerCase()=="p"&&(sq[1]=="8"||sq[1]=="1"))uci+="q";
 if(p&&p.l&&!p.l.split(" ").includes(uci.slice(0,4))){playSound("illegal");refresh();return}   // illegal move: nothing happens, no waiting
 answerMove(uci)}
async function answerMove(uci){const p=L.plies[i];locked=true;const my=token;
 const keep=Object.assign({},pos),keepLast=last.slice();
 asked.add(p.c);applyUci(uci);refresh();   // the piece moves straight away
 const r=await post("/review/answer",{card_id:p.c,uci});if(my!=token)return;
 if(r.illegal){playSound("illegal");pos=keep;last=keepLast;locked=false;sel=null;refresh();return}   // not a legal move: piece goes back, no penalty
 if(!r.correct){await failGame(my);return}
 if(uci.slice(0,4)==p.u.slice(0,4)){sans.push(p.s);i++;refresh();step(my);return}
 await sleep(1000);if(my!=token)return;   // another good move: carry on with this line's move
 pos=keep;last=keepLast;quiet=true;applyUci(p.u);quiet=false;sans.push(p.s);i++;refresh();step(my)}
async function failGame(my){over=true;locked=true;queue=[];session=false;
 await post("/review/line_done",{line_id:sFirst,passed:false,wrong:1});if(my!=token)return;
 playSound("fail");box("<b style='font-size:1.1rem'>You failed.</b><br>Come back in 4 hours to try again.","done")}
async function finish(my){locked=true;
 if(queue.length){box("<b style='font-size:1.1rem'>Line completed</b>","next");return}
 over=true;session=false;
 const d=await post("/review/line_done",{line_id:sFirst,passed:true,wrong:0});if(my!=token)return;
 box("<b style='font-size:1.1rem'>Game completed</b><br>Well done."+(d.next_in?"<br>This game will appear in "+fmt(d.next_in)+".":""),"done")}
$("nextLine").onclick=()=>{boxOff();playNext()};
$("done").onclick=loadHome;
$("pback").onclick=loadHome;

const DN=["Mon","Tue","Wed","Thu","Fri","Sat","Sun"];
const TZ=(()=>{try{return Intl.DateTimeFormat().resolvedOptions().timeZone||"UTC"}catch(e){return"UTC"}})();
(function(){const s=$("sh");for(let h=0;h<24;h++){const o=document.createElement("option");o.value=h;o.textContent=(h%12||12)+":00 "+(h<12?"am":"pm");s.appendChild(o)}
 const d=$("sd");DN.forEach((n,k)=>{const l=document.createElement("label");l.style.marginRight="8px";l.innerHTML='<input type="checkbox" class="dd" value="'+k+'"> '+n;d.appendChild(l)});
 $("tzn").textContent="("+TZ+")"})();
function showRem(r,note){$("sh").value=r.send_hour==null?8:r.send_hour;
 const sel=r.send_days||"0123456";document.querySelectorAll(".dd").forEach(c=>c.checked=sel.includes(c.value));
 $("em").value=r.email||"";$("en").checked=!!r.enabled;
 $("rs").textContent=note||(!r.email?"":r.verified?"Confirmed \u2713":"Waiting for you to confirm by email")}
get("/review/settings").then(r=>showRem(r)).catch(()=>{});
$("sv").onclick=async()=>{const r=await post("/review/settings",{email:$("em").value,enabled:$("en").checked,send_hour:+$("sh").value,
 send_days:[...document.querySelectorAll(".dd")].filter(c=>c.checked).map(c=>c.value).join(""),tz:TZ,tz_offset:-new Date().getTimezoneOffset()});
 if(r.status=="error"){$("rs").textContent=r.message}else{showRem(r,r.note)}};
loadHome();
</script></body></html>"""
