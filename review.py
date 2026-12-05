"""Spaced-repetition review for saved repertoires (Chessable-style).

Every position in a saved line where it is YOUR turn becomes a card.
Correct answers push the card further away (1, 3, 7, 16, 35... days);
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

INTERVAL_DAYS = [0, 1, 3, 7, 16, 35, 70, 140, 270]  # index = level; level 0 = due now
DAY = 86400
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


def sync_cards(username):
    store = db.load_repertoire_store(username)
    digest = _sha(json.dumps(store, sort_keys=True, ensure_ascii=False))
    if db.get_review_digest(username) == digest:
        return
    db.review_sync(username, build_cards(store), int(time.time()))
    db.set_review_digest(username, digest)


def schedule(level, correct, now):
    """Returns (new_level, due_ts)."""
    if correct:
        new = min(level + 1, len(INTERVAL_DAYS) - 1)
        return new, now + INTERVAL_DAYS[new] * DAY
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
        s = db.review_summary(user, now)
        cols = s["collections"]
        return jsonify({
            "status": "ok",
            "due": sum(c["due"] for c in cols),
            "total": sum(c["total"] for c in cols),
            "collections": cols,
            "next_in": (s["next_due_ts"] - now) if s["next_due_ts"] else None,
        })

    @app.route("/review/next", methods=["POST"])
    @require_auth_api
    def review_next():
        data = request.get_json(silent=True) or {}
        user, now = current_user(), int(time.time())
        card, remaining = db.review_next(user, now, data.get("side"), data.get("collection"), data.get("exclude"))
        if not card:
            s = db.review_summary(user, now)
            return jsonify({"status": "ok", "card": None, "remaining": 0,
                            "next_in": (s["next_due_ts"] - now) if s["next_due_ts"] else None})
        return jsonify({"status": "ok", "remaining": remaining, "card": {
            "card_id": card["card_id"], "fen": card["fen"], "orientation": card["side"],
            "line": card["line"], "last_uci": card["last_uci"], "collection": card["collection"],
        }})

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
        return {"status": "ok", "email": r["email"] if r else "", "verified": bool(r and r["verified"]),
                "enabled": bool(r and r["enabled"]), "email_ready": mailer.is_configured()}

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
.top{display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:8px}
a.back{color:var(--accent);text-decoration:none}
select,button{font:inherit;padding:8px 12px;border-radius:8px;border:1px solid #888;background:var(--card);color:var(--fg)}
button.primary{background:var(--accent);border-color:var(--accent);color:#fff}
#board{display:grid;grid-template-columns:repeat(8,minmax(0,1fr));grid-template-rows:repeat(8,minmax(0,1fr));width:100%;aspect-ratio:1;border-radius:6px;overflow:hidden;user-select:none;touch-action:manipulation}
.sq{display:flex;align-items:center;justify-content:center;font-size:min(9vw,50px);line-height:1;cursor:pointer;position:relative;min-width:0;min-height:0;overflow:hidden;aspect-ratio:1}.sq span{display:block;line-height:1;pointer-events:none}
.sq.l{background:var(--light)}.sq.d{background:var(--dark)}
.sq.sel{box-shadow:inset 0 0 0 4px #f6c90e}.sq.ok{box-shadow:inset 0 0 0 5px #2ecc71}.sq.bad{box-shadow:inset 0 0 0 5px #e74c3c}.sq.last{background-image:linear-gradient(rgba(255,235,59,.35),rgba(255,235,59,.35))}
.pw{color:#fff;text-shadow:0 0 2px #000,0 0 2px #000,0 0 3px #000}.pb{color:#111;text-shadow:0 0 1px #fff}
#line{margin:10px 0 4px;font-size:1.05rem}#msg{min-height:1.6em;font-weight:600;margin:6px 0}
.good{color:#2ecc71}.err{color:#e74c3c}.muted{opacity:.7}
</style></head><body><div class="wrap">
<div class="top"><a class="back" href="/">&larr; Board</a><span id="count" class="muted"></span>
<select id="pick"></select></div>
<details id="rem" style="margin-bottom:10px"><summary>📧 Email reminders</summary>
<div style="padding:8px 0"><input id="em" type="email" placeholder="you@example.com" style="width:100%;padding:8px;border-radius:8px;border:1px solid #888;background:var(--card);color:var(--fg)">
<label style="display:block;margin:8px 0"><input id="en" type="checkbox"> Email me a daily reminder when lines are due</label>
<button id="sv" class="primary">Save</button> <span id="rs" class="muted"></span></div></details>
<div id="board"></div>
<div id="line" class="muted"></div><div id="msg"></div>
<button id="cont" class="primary" style="display:none">Continue</button>
</div>
<script>
const G={"p":"\u265F","n":"\u265E","b":"\u265D","r":"\u265C","q":"\u265B","k":"\u265A"};
let card=null,sel=null,locked=false,flip=false,pos={};
const $=id=>document.getElementById(id);
const post=(u,b)=>fetch(u,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(b||{})}).then(r=>{if(r.status==401){location.href="/";throw 0}return r.json()});
function parse(fen){const m={};fen.split(" ")[0].split("/").forEach((row,i)=>{let f=0;for(const ch of row){if(/\d/.test(ch))f+=+ch;else{m["abcdefgh"[f]+(8-i)]=ch;f++}}});return m}
function draw(extra){extra=extra||{};const b=$("board");b.innerHTML="";
 for(let r=0;r<8;r++)for(let c=0;c<8;c++){const f=flip?7-c:c,rk=flip?r+1:8-r,sq="abcdefgh"[f]+rk;
  const d=document.createElement("div");d.className="sq "+(((f+rk)%2)?"l":"d");
  if(sq==sel)d.classList.add("sel");if(extra[sq])d.classList.add(extra[sq]);
  const p=pos[sq];if(p){const s=document.createElement("span");s.textContent=G[p.toLowerCase()];s.className=p==p.toUpperCase()?"pw":"pb";d.appendChild(s)}
  d.onclick=()=>click(sq);b.appendChild(d)}}
function mine(p){return p&&((card.orientation=="white")==(p==p.toUpperCase()))}
async function click(sq){if(locked||!card)return;
 if(!sel){if(mine(pos[sq])){sel=sq;draw()}return}
 if(sq==sel){sel=null;draw();return}
 if(mine(pos[sq])){sel=sq;draw();return}
 const from=sel,uci=from+sq;sel=null;locked=true;
 const r=await post("/review/answer",{card_id:card.card_id,uci});
 if(r.correct){$("msg").innerHTML='<span class="good">\u2713 '+r.san+'</span>';draw({[from]:"ok",[sq]:"ok"});setTimeout(()=>load(card.card_id),700)}
 else{$("msg").innerHTML='<span class="err">Not in your repertoire.</span> Correct: <b>'+r.accepted.join(" or ")+'</b>';
  const x={[from]:"bad",[sq]:"bad"};r.accepted_uci.forEach(u=>{x[u.slice(0,2)]="ok";x[u.slice(2,4)]="ok"});draw(x);
  $("cont").style.display="inline-block"}}
$("cont").onclick=()=>{$("cont").style.display="none";load(card.card_id)};
async function load(exclude){locked=true;$("msg").textContent="";
 const [side,coll]=$("pick").value?JSON.parse($("pick").value):[null,null];
 const r=await post("/review/next",{side,collection:coll,exclude});
 if(!r.card){card=null;pos={};flip=false;draw();$("count").textContent="";
  $("line").textContent="";let t="All caught up \u2014 nothing due right now.";
  if(r.next_in){const h=Math.round(r.next_in/3600);t+=" Next review in "+(h<48?h+" hours":Math.round(h/24)+" days")+"."}
  $("msg").textContent=t;return}
 card=r.card;pos=parse(card.fen);flip=card.orientation=="black";sel=null;locked=false;
 $("count").textContent=r.remaining+" due";$("line").textContent=(card.line?card.line+" ":"")+"\u2014 your move?";
 const lm={};if(card.last_uci){lm[card.last_uci.slice(0,2)]="last";lm[card.last_uci.slice(2,4)]="last"}draw(lm)}
async function init(){const s=await fetch("/review/summary").then(r=>r.json());
 const p=$("pick");p.innerHTML='<option value="">All repertoires ('+s.due+' due)</option>';
 s.collections.forEach(c=>{const o=document.createElement("option");o.value=JSON.stringify([c.side,c.collection]);o.textContent=c.collection+" ("+c.side+") \u2013 "+c.due+" due / "+c.total;p.appendChild(o)});
 p.onchange=()=>load(null);
 if(!s.total){$("msg").textContent="No cards yet. Save a repertoire on the board first, then come back.";draw();return}
 load(null)}
function showRem(r,note){$("em").value=r.email||"";$("en").checked=!!r.enabled;
 $("rs").textContent=note||(!r.email?"":r.verified?"Confirmed \u2713":"Waiting for you to confirm by email")}
fetch("/review/settings").then(r=>r.json()).then(r=>showRem(r)).catch(()=>{});
$("sv").onclick=async()=>{const r=await post("/review/settings",{email:$("em").value,enabled:$("en").checked});
 if(r.status=="error"){$("rs").textContent=r.message}else{showRem(r,r.note)}};
init();
</script></body></html>"""
