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


def pick_active(user, lines, now, limit):
    """Choose which GAMES are due today, and for each one the line to practise.
    - A game's lines go in order: main line first, then side branches. A branch only
      comes up after the line before it was passed.
    - Games take turns: the one practised longest ago goes first.
    - A game that was failed comes back 4 hours later, ahead of everyone else. If fewer
      games failed than the daily number, each failed game can be swapped for the game
      that would have come next. If as many failed as the daily number, no swap.
    Returns (active_lines, alternatives)."""
    day = lambda t: (t + 11 * 3600) // DAY
    today = day(now)
    states = db.get_game_states(user)
    games = {}
    for l in lines:
        games.setdefault(l["gkey"], []).append(l)
    failed_ready, fresh = [], []
    for gk, ls in games.items():
        ls.sort(key=lambda l: l["k"])
        stt = states.get(gk) or {"stage": 0, "last_turn": 0, "failed": 0}
        cur = (next((l for l in ls if l["k"] >= stt["stage"] and l["due"]), None)
               or next((l for l in ls if l["due"]), None))
        if not cur:
            continue
        cur = dict(cur)
        if stt.get("failed"):
            if now - stt["last_turn"] >= FAIL_RETURN_SECONDS:
                cur["failed"] = True
                failed_ready.append((stt["last_turn"], cur))
            # failed less than 4 hours ago: rests until then
            continue
        cur["failed"] = False
        fresh.append((stt["last_turn"], _sha(f"{user}|{today}|{gk}"), cur))
    failed_ready.sort(key=lambda t: t[0])
    fresh.sort(key=lambda t: (t[0], t[1]))
    fl = [c for _, c in failed_ready]
    fr = [c[2] for c in fresh]
    n = max(1, limit)
    if len(fl) >= n:
        return fl[:n], []
    active = fl + fr[:n - len(fl)]
    alts = fr[n - len(fl): n - len(fl) + len(fl)]
    return active, alts


def active_lines(user, now):
    lines = db.review_lines_with_due(user, now)
    act, alts = pick_active(user, lines, now, db.get_daily_limit(user))
    ids = {l["line_id"] for l in act}
    for l in lines:
        l["active"] = l["line_id"] in ids
    active_lines.alts = alts
    return lines, act


def _brief(l):
    return {"side": l["side"], "collection": l["collection"], "line_id": l["line_id"],
            "game": l.get("gtitle") or l["title"], "line": l["title"]}


def _today_json(act, alts):
    out, ai = [], 0
    for l in act:
        e = _brief(l)
        e["failed"] = bool(l.get("failed"))
        e["alt"] = None
        if e["failed"] and ai < len(alts):
            e["alt"] = _brief(alts[ai])
            ai += 1
        out.append(e)
    return out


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
        new = min(level + 1, len(INTERVAL_SECONDS) - 1)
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
        alts = list(getattr(active_lines, "alts", []))
        agg = {}
        active_games = {l["gkey"] for l in act}
        wait_seen = set()
        for l in lines:
            a = agg.setdefault((l["side"], l["collection"]), {"lines": 0, "lines_due": 0, "waiting": 0})
            a["lines"] += 1
            a["lines_due"] += 1 if l["active"] else 0
            if l["due"] and l["gkey"] not in active_games and l["gkey"] not in wait_seen:
                wait_seen.add(l["gkey"])
                a["waiting"] += 1
        cols = [{"side": k[0], "collection": k[1], **v} for k, v in agg.items()]
        cols.sort(key=lambda c: (c["side"], c["collection"].lower()))
        nxt = act[0] if act else None
        return jsonify({
            "status": "ok",
            "due": len(act),
            "waiting": sum(c["waiting"] for c in cols),
            "total": sum(c["lines"] for c in cols),
            "limit": db.get_daily_limit(user),
            "today": _today_json(act, alts),
            "collections": cols,
            "next": {"side": nxt["side"], "collection": nxt["collection"], "line_id": nxt["line_id"]} if nxt else None,
            "next_in": (cards["next_due_ts"] - now) if cards["next_due_ts"] else None,
        })

    @app.route("/review/limit", methods=["POST"])
    @require_auth_api
    def review_limit():
        data = request.get_json(silent=True) or {}
        try:
            n = int(data.get("limit"))
            if n < 2 or n > 5:
                raise ValueError
        except (TypeError, ValueError):
            return jsonify({"status": "error", "message": "Choose a number from 2 to 5."}), 400
        db.set_daily_limit(current_user(), n)
        return jsonify({"status": "ok", "limit": n})

    @app.route("/review/lines")
    @require_auth_api
    def review_lines():
        user, now = current_user(), int(time.time())
        allv, act = active_lines(user, now)
        side, coll = request.args.get("side"), request.args.get("collection")
        lines = [l for l in allv if l["side"] == side and l["collection"] == coll]
        lines.sort(key=lambda l: (0 if l["active"] else (1 if l["due"] else 2), l["title"].lower()))
        return jsonify({"status": "ok", "lines": [
            {"line_id": l["line_id"], "title": l["title"], "due": l["due"] if l["active"] else 0,
             "queued": bool(l["due"] and not l["active"]), "total": l["total"]} for l in lines]})

    @app.route("/review/line", methods=["POST"])
    @require_auth_api
    def review_line():
        user, now = current_user(), int(time.time())
        data = request.get_json(silent=True) or {}
        line = db.review_get_line(user, str(data.get("line_id") or ""))
        if not line:
            return jsonify({"status": "error", "message": "Line not found."}), 404
        gst = db.get_game_states(user).get(line["gkey"]) or {}
        force = bool(gst.get("failed") and gst.get("stage") == line["k"])
        due = db.review_due_card_ids(user, now)
        plies = [dict(p, d=bool(p["c"] and p["c"] in due)) for p in line["data"]["plies"]]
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
        stage = line["k"] + 1 if passed else line["k"]
        db.set_game_state(user, line["gkey"], stage, now, 0 if passed else 1, fail_days)
        return jsonify({"status": "ok"})

    @app.route("/review/answer", methods=["POST"])
    @require_auth_api
    def review_answer():
        data = request.get_json(silent=True) or {}
        user, now = current_user(), int(time.time())
        card = db.review_get(user, str(data.get("card_id") or ""))
        if not card:
            return jsonify({"status": "error", "message": "Card not found."}), 404
        guess = str(data.get("uci") or "").strip().lower()[:4]
        hit = next((a for a in card["accepted"] if a["uci"][:4] == guess), None)
        level, due = schedule(card["level"], bool(hit), now)
        db.review_update(user, card["card_id"], level, due, 1 if hit else 0, 0 if hit else 1, now)
        if hit:
            return jsonify({"status": "ok", "correct": True, "san": hit["san"]})
        return jsonify({"status": "ok", "correct": False,
                        "accepted": [a["san"] for a in card["accepted"]],
                        "accepted_uci": [a["uci"] for a in card["accepted"]]})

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
<style>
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
.sq.sel{box-shadow:inset 0 0 0 4px #f6c90e}.sq.ok{box-shadow:inset 0 0 0 5px #2ecc71}.sq.bad{box-shadow:inset 0 0 0 5px #e74c3c}.sq.last{background-image:linear-gradient(rgba(255,235,59,.35),rgba(255,235,59,.35))}
.pw{color:#fff;text-shadow:0 0 2px #000,0 0 2px #000,0 0 3px #000}.pb{color:#111;text-shadow:0 0 1px #fff}
#moves{margin:10px 0 4px;min-height:1.4em}#msg{min-height:1.6em;font-weight:600;margin:6px 0}
.good{color:#2ecc71}.err{color:#e74c3c}.muted{opacity:.7}h2{margin:6px 0 10px;font-size:1.15rem}
input[type=email]{width:100%;padding:8px;border-radius:8px;border:1px solid #888;background:var(--card);color:var(--fg)}
</style></head><body><div class="wrap">

<div id="home">
 <div class="top"><a class="back" href="/">&larr; Board</a><span id="hsum" class="muted"></span></div>
 <button id="nextBtn" class="primary row" style="justify-content:center">Review next game</button>
 <div class="muted" style="margin:8px 0">Games due at a time: <input id="lim" type="number" min="2" max="5" style="width:60px;padding:4px;border-radius:6px;border:1px solid #888;background:var(--card);color:var(--fg)"> <span id="limsum"></span></div>
 <h2>Today</h2><div id="today"></div>
 <h2>Collections</h2><div id="cols"></div>
 <details style="margin-top:14px"><summary>&#128231; Email reminders</summary>
  <div style="padding:8px 0"><input id="em" type="email" placeholder="you@example.com">
  <label style="display:block;margin:8px 0"><input id="en" type="checkbox"> Email me a daily reminder when lines are due</label>
  <div class="muted" style="margin:8px 0">Send at <select id="sh"></select> <small id="tzn"></small></div>
  <div class="muted" style="margin:8px 0" id="sd"></div>
  <button id="sv" class="primary">Save</button> <span id="rs" class="muted"></span></div></details>
</div>

<div id="lines" style="display:none">
 <div class="top"><button class="link" id="lback">&larr; Collections</button><span id="lname" class="muted"></span></div>
 <div id="linelist"></div>
</div>

<div id="pick" style="display:none">
 <div class="top"><button class="link" id="kback">&larr; Lines</button><span id="ktitle" class="muted"></span></div>
 <button id="kstart" class="primary row" style="justify-content:center">Start from the beginning</button>
 <p class="muted" style="margin:12px 0 6px">Or tap a move to start right after it. You will see all the moves leading there first. A dot marks a move that is yours.</p>
 <div id="chips" style="display:flex;flex-wrap:wrap;gap:6px"></div>
</div>

<div id="play" style="display:none">
 <div class="top"><button class="link" id="pback">&larr; Games</button><span id="ptitle" class="muted"></span></div>
 <div id="board"></div>
 <div id="moves" class="muted"></div><div id="msg"></div>
 <button id="cont" class="primary" style="display:none">Continue</button>
 <div id="endbtns" style="display:none"><button id="again" class="primary">Next game</button> <button id="toLines">Back to games</button></div>
</div>

</div>
<script>
const G={"p":"\u265F","n":"\u265E","b":"\u265D","r":"\u265C","q":"\u265B","k":"\u265A"};
const $=id=>document.getElementById(id), sleep=ms=>new Promise(r=>setTimeout(r,ms));
const post=(u,b)=>fetch(u,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(b||{})}).then(r=>{if(r.status==401){location.href="/";throw 0}return r.json()});
const get=u=>fetch(u).then(r=>{if(r.status==401){location.href="/";throw 0}return r.json()});
const show=v=>{["home","lines","pick","play"].forEach(x=>$(x).style.display=x==v?"block":"none")};
let cur=null, L=null, i=0, pos={}, flip=false, sel=null, locked=true, last=[], sans=[], st={ok:0,bad:0}, token=0, startFull=1, startWhite=true;

function parse(fen){const m={};fen.split(" ")[0].split("/").forEach((row,k)=>{let f=0;for(const ch of row){if(/\d/.test(ch))f+=+ch;else{m["abcdefgh"[f]+(8-k)]=ch;f++}}});return m}
function applyUci(u){const f=u.slice(0,2),t=u.slice(2,4),p=pos[f];if(!p)return;
 if(p.toLowerCase()=="p"&&f[0]!=t[0]&&!pos[t])delete pos[t[0]+f[1]];
 if(p.toLowerCase()=="k"&&Math.abs(f.charCodeAt(0)-t.charCodeAt(0))==2){const r=f[1];if(t[0]=="g"){pos["f"+r]=pos["h"+r];delete pos["h"+r]}else{pos["d"+r]=pos["a"+r];delete pos["a"+r]}}
 delete pos[f];pos[t]=u.length>4?(p==p.toUpperCase()?u[4].toUpperCase():u[4].toLowerCase()):p;last=[f,t]}
function draw(extra){extra=extra||{};const b=$("board");b.innerHTML="";
 for(let r=0;r<8;r++)for(let c=0;c<8;c++){const f=flip?7-c:c,rk=flip?r+1:8-r,sq="abcdefgh"[f]+rk;
  const d=document.createElement("div");d.className="sq "+(((f+rk)%2)?"d":"l");
  if(sq==sel)d.classList.add("sel");if(last.includes(sq))d.classList.add("last");if(extra[sq])d.classList.add(extra[sq]);
  if(c==0){const n=document.createElement("i");n.className="co r";n.textContent=rk;d.appendChild(n)}
  if(r==7){const n=document.createElement("i");n.className="co f";n.textContent="abcdefgh"[f];d.appendChild(n)}
  const p=pos[sq];if(p){const s=document.createElement("span");s.textContent=G[p.toLowerCase()];s.className=p==p.toUpperCase()?"pw":"pb";d.appendChild(s)}
  d.onclick=()=>click(sq);b.appendChild(d)}}
function movesText(){let n=startFull,w=startWhite,o=[];sans.forEach((s,k)=>{if(w)o.push(n+". "+s);else{o.push(k==0?n+"... "+s:s);n++}w=!w});return o.join(" ")}
function refresh(extra){$("moves").textContent=movesText();draw(extra)}
const mine=p=>p&&((L.side=="white")==(p==p.toUpperCase()));

async function loadHome(){show("home");const s=await get("/review/summary");
 $("hsum").textContent=s.due+" game"+(s.due==1?"":"s")+" due";
 $("lim").value=s.limit;$("limsum").textContent=s.waiting?("("+s.waiting+" more waiting)"):"";window._next=s.next;renderToday(s.today||[],s.limit);
 const c=$("cols");c.innerHTML="";
 if(!s.total){c.innerHTML='<p class="muted">No lines yet. Save a White or Black collection on the board first, then come back.</p>'}
 s.collections.forEach(x=>{const b=document.createElement("button");b.className="row";
  b.innerHTML="<span>"+x.collection.replace(/</g,"&lt;")+" <small>("+x.side+") \u00b7 "+x.lines+" line"+(x.lines==1?"":"s")+"</small></span>";
  const p=document.createElement("span");p.className="pill"+(x.lines_due?"":" none");p.textContent=x.lines_due+" due";b.appendChild(p);
  b.onclick=()=>openLines(x);c.appendChild(b)});
 if(!s.due){$("nextBtn").textContent=s.next_in?"All caught up \u2014 next review in "+(s.next_in<172800?Math.round(s.next_in/3600)+" hours":Math.round(s.next_in/86400)+" days"):"Nothing due";$("nextBtn").disabled=true}
 else{$("nextBtn").textContent="Review next game";$("nextBtn").disabled=false}
 window._cols=s.collections}
function esc(t){return String(t).replace(/</g,"&lt;")}
function go(g){cur={side:g.side,collection:g.collection};startLine(g.line_id)}
function renderToday(t,limit){const el=$("today");el.innerHTML="";
 if(!t.length){el.innerHTML='<p class="muted">Nothing due right now.</p>';return}
 const forced=t.length>=limit&&t.every(g=>g.failed);
 t.forEach(g=>{const b=document.createElement("button");b.className="row";
  b.innerHTML="<span>"+esc(g.game)+" <small>"+(g.failed?"(failed last time \u2014 retry)":"")+"</small></span>";
  const p=document.createElement("span");p.className="pill";p.textContent=g.failed?"retry":"due";b.appendChild(p);
  b.onclick=()=>go(g);el.appendChild(b);
  if(g.alt){const a=document.createElement("button");a.className="row";a.style.marginLeft="18px";a.style.width="calc(100% - 18px)";
   a.innerHTML="<span><small>Instead, practise: </small>"+esc(g.alt.game)+"</span>";a.onclick=()=>go(g.alt);el.appendChild(a)}});
 if(forced){const n=document.createElement("p");n.className="muted";n.textContent="These failed games must be practised before anything new.";el.appendChild(n)}}
async function openLines(x){cur=x;show("lines");$("lname").textContent=x.collection;
 const r=await get("/review/lines?side="+x.side+"&collection="+encodeURIComponent(x.collection));
 const el=$("linelist");el.innerHTML="";
 r.lines.forEach(l=>{const b=document.createElement("button");b.className="row";
  b.innerHTML="<span>"+l.title.replace(/</g,"&lt;")+"</span>";
  const p=document.createElement("span");p.className="pill"+(l.due?"":" none");p.textContent=l.due?l.due+" due":(l.queued?"waiting":"done");
  const q=document.createElement("span");q.className="pill none";q.textContent="pick start";q.style.marginLeft="auto";q.style.marginRight="6px";
  q.onclick=e=>{e.stopPropagation();openPick(l.line_id)};
  b.appendChild(q);b.appendChild(p);
  b.onclick=()=>startLine(l.line_id);el.appendChild(b)});
 window._lines=r.lines}
$("nextBtn").onclick=()=>{const n=window._next;if(!n)return;cur={side:n.side,collection:n.collection};startLine(n.line_id)};
$("lim").onchange=async()=>{const r=await post("/review/limit",{limit:$("lim").value});if(r.status=="ok")loadHome();else $("limsum").textContent=r.message};
$("lback").onclick=loadHome;
$("pback").onclick=$("toLines").onclick=()=>{token++;cur?openLines(cur):loadHome()};

async function openPick(id){const d=await post("/review/line",{line_id:id});if(d.status!="ok")return;
 show("pick");$("ktitle").textContent=d.title;$("kback").onclick=()=>cur?openLines(cur):loadHome();
 $("kstart").onclick=()=>startLine(id);
 const f=d.start_fen.split(" "),sw=f[1]!="b";let n=parseInt(f[5]||"1")||1,w=sw;const c=$("chips");c.innerHTML="";
 d.plies.forEach((p,k)=>{const b=document.createElement("button");b.style.padding="6px 10px";
  const num=w?n+". ":(k==0?n+"... ":"");b.textContent=num+p.s+(p.c?" \u2022":"");
  if(!w)n++;w=!w;b.onclick=()=>startLine(id,k+1);c.appendChild(b)})}
async function startLine(id,from){from=from||0;const my=++token;L=await post("/review/line",{line_id:id});
 if(L.status!="ok")return;L.force=!!L.force||from>0;show("play");$("ptitle").textContent=L.title+(L.force&&from==0?" \u2022 full replay":"");$("endbtns").style.display="none";$("cont").style.display="none";
 pos=parse(L.start_fen);flip=L.side=="black";i=0;sans=[];last=[];st={ok:0,bad:0};sel=null;
 const f=L.start_fen.split(" ");startWhite=f[1]!="b";startFull=parseInt(f[5]||"1")||1;
 $("msg").textContent="";
 for(let k=0;k<from&&k<L.plies.length;k++){applyUci(L.plies[k].u);sans.push(L.plies[k].s);i++}
 refresh();step(my)}
async function step(my){
 while(my==token){
  if(i>=L.plies.length)return finish();
  const p=L.plies[i];
  if(p.c&&(p.d||L.force)){locked=false;$("msg").textContent="Your move";refresh();return}
  locked=true;await sleep(p.c?450:650);if(my!=token)return;
  applyUci(p.u);sans.push(p.s);i++;$("msg").textContent=p.c?"(known)":"";refresh()}}
async function click(sq){if(locked||!L)return;const p=L.plies[i];
 if(!sel){if(mine(pos[sq])){sel=sq;refresh()}return}
 if(sq==sel){sel=null;refresh();return}
 if(mine(pos[sq])){sel=sq;refresh();return}
 const from=sel,pc=pos[from];sel=null;locked=true;const my=token;
 let uci=from+sq;if(pc&&pc.toLowerCase()=="p"&&(sq[1]=="8"||sq[1]=="1"))uci+="q";
 const r=await post("/review/answer",{card_id:p.c,uci});if(my!=token)return;
 if(r.correct){st.ok++;const same=uci.slice(0,4)==p.u.slice(0,4);
  $("msg").innerHTML='<span class="good">\u2713 '+r.san+'</span>'+(same?"":' <small>(also valid \u2014 this line continues with '+p.s+')</small>');
  refresh({[from]:"ok",[sq]:"ok"});await sleep(same?600:1500);if(my!=token)return;
  applyUci(p.u);sans.push(p.s);i++;refresh();step(my)}
 else{st.bad++;$("msg").innerHTML='<span class="err">Not in your repertoire.</span> Correct: <b>'+r.accepted.join(" or ")+'</b>';
  const x={[from]:"bad",[sq]:"bad"};r.accepted_uci.forEach(u=>{x[u.slice(0,2)]="ok";x[u.slice(2,4)]="ok"});refresh(x);
  $("cont").style.display="inline-block"}}
$("cont").onclick=()=>{$("cont").style.display="none";const p=L.plies[i],my=token;applyUci(p.u);sans.push(p.s);i++;refresh();step(my)};
async function finish(){locked=true;$("msg").innerHTML="Line finished \u2014 <span class='good'>"+st.ok+" correct</span>"+(st.bad?", <span class='err'>"+st.bad+" to practise again</span>":"");
 $("endbtns").style.display="block";
 await post("/review/line_done",{line_id:L.line_id,passed:st.bad==0,wrong:st.bad});
 const s=await get("/review/summary");const nxt=s.next;$("again").style.display=nxt?"inline-block":"none";
 $("again").onclick=()=>{cur={side:nxt.side,collection:nxt.collection};startLine(nxt.line_id)}}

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
