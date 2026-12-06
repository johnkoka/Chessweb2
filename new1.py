import io
import json
import math
import os
import random
import re
import shutil
import threading
import chess
import chess.engine
import chess.pgn
import db

REPERTOIRE_STORE_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "repertoires.json"
)


def find_stockfish_path():
    env_path = os.environ.get("STOCKFISH_PATH", "").strip()
    if env_path and os.path.isfile(env_path):
        return env_path

    base_dir = os.path.dirname(os.path.abspath(__file__))
    cwd = os.getcwd()
    chess_root = r"C:\Users\JohnK\chess"

    search_folders = [
        chess_root,
        os.path.join(chess_root, "stockfish"),
        cwd,
        os.path.join(cwd, "stockfish"),
        base_dir,
        os.path.join(base_dir, "stockfish"),
    ]

    exact_names = [
        "stockfish-windows-x86-64-universal.exe",
        "stockfish-windows-x86-64-universal",
        "stockfish.exe",
        "stockfish",
    ]

    for folder in search_folders:
        for name in exact_names:
            full = os.path.join(folder, name)
            if os.path.isfile(full):
                return full

    for cmd in ("stockfish.exe", "stockfish"):
        found = shutil.which(cmd)
        if found and os.path.isfile(found):
            return found

    for folder in search_folders:
        if os.path.isdir(folder):
            for fname in os.listdir(folder):
                low = fname.lower()
                if low.startswith("stockfish") and (low.endswith(".exe") or "." not in low):
                    full = os.path.join(folder, fname)
                    if os.path.isfile(full):
                        return full

    fallback_unix = [
        "/data/data/com.termux/files/usr/bin/stockfish",
        "/usr/games/stockfish",
        "/usr/bin/stockfish",
        "/usr/local/bin/stockfish",
    ]
    for path in fallback_unix:
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path

    return None


def san_to_spoken(san_str):
    """Converts SAN notation like 'Nf3', 'O-O', or 'Bxe5+' into natural spoken words."""
    cleaned = str(san_str or "").strip()
    if not cleaned:
        return ""

    is_check = cleaned.endswith("+")
    is_mate = cleaned.endswith("#")
    core = cleaned.rstrip("+#")

    if core == "O-O-O":
        spoken = "castles queenside"
    elif core == "O-O":
        spoken = "castles kingside"
    else:
        piece_map = {
            "K": "king ",
            "Q": "queen ",
            "R": "rook ",
            "B": "bishop ",
            "N": "knight ",
        }
        prefix = ""
        rest = core
        if rest and rest[0] in piece_map:
            prefix = piece_map[rest[0]]
            rest = rest[1:]

        if "=" in rest:
            base_part, promo_sym = rest.split("=", 1)
            promo_map = {"Q": "queen", "R": "rook", "B": "bishop", "N": "knight"}
            promo_word = promo_map.get(promo_sym.upper(), "queen")
            rest = f"{base_part} promotes to {promo_word}"

        rest = rest.replace("x", " takes ")
        rest = re.sub(r"([a-h])([1-8])", r"\1 \2", rest)
        spoken = f"{prefix}{rest}".strip()
        spoken = re.sub(r"\s+", " ", spoken)

    if is_mate:
        spoken += ", checkmate"
    elif is_check:
        spoken += ", check"
    return spoken


def parse_spoken_or_san_to_move(board, raw_move):
    """Resolves a UCI string, SAN move, or spoken move phrase (e.g. 'e4', 'knight f3',
    'bishop g2', 'king e1', 'castles') into a legal chess.Move on `board`.
    """
    if board is None or raw_move is None:
        return None

    text = str(raw_move).strip()
    if not text:
        return None

    # 1. Exact UCI match first (e.g. 'e2e4', 'g1f3', 'e7e8q')
    low_compact = re.sub(r"\s+", "", text.lower())
    if re.fullmatch(r"[a-h][1-8][a-h][1-8][qrbn]?", low_compact):
        try:
            mv = chess.Move.from_uci(low_compact)
            if mv in board.legal_moves:
                return mv
        except ValueError:
            pass

    # 2. Direct SAN match (e.g. 'e4', 'Nf3', 'Bg2', 'O-O')
    for mv in board.legal_moves:
        san = board.san(mv)
        san_clean = san.rstrip("+#").lower()
        if san.lower() == text.lower() or san_clean == text.lower():
            return mv

    # 3. Spoken / natural phrase normalization
    phrase = text.lower()
    phrase = re.sub(r"[^a-z0-9\s\-]", " ", phrase)
    phrase = re.sub(r"\s+", " ", phrase).strip()

    # Handle castling phrases
    if "queen side" in phrase or "queenside" in phrase or "long castle" in phrase or "castle long" in phrase:
        for mv in board.legal_moves:
            if board.is_queenside_castling(mv):
                return mv
    if "king side" in phrase or "kingside" in phrase or "short castle" in phrase or "castle short" in phrase:
        for mv in board.legal_moves:
            if board.is_kingside_castling(mv):
                return mv
    if phrase in ("castle", "castles", "o o", "oh oh"):
        for mv in board.legal_moves:
            if board.is_castling(mv):
                return mv

    # Normalize common speech-to-text homophones and piece words
    replacements = [
        (r"\b(night|knite|nigh)\b", " knight "),
        (r"\b(bishops|bishup|bishap)\b", " bishop "),
        (r"\b(rooks|ruk)\b", " rook "),
        (r"\b(queens|kween)\b", " queen "),
        (r"\b(kings|king's)\b", " king "),
        (r"\b(pawns|pon|pown)\b", " pawn "),
        (r"\b(captures|capture|takes|take|x)\b", " takes "),
        (r"\b(promotes to|promote to|promotes|promote)\b", " promotes "),
        (r"\b(checkmate|mate)\b", " "),
        (r"\b(check)\b", " "),
        (r"\b(for|four)\b", " 4 "),
        (r"\b(to|too|two)\b", " 2 "),
        (r"\b(one|won)\b", " 1 "),
        (r"\b(three|tree)\b", " 3 "),
        (r"\b(five)\b", " 5 "),
        (r"\b(six|sex|sicks)\b", " 6 "),
        (r"\b(seven)\b", " 7 "),
        (r"\b(eight|ate)\b", " 8 "),
        (r"\b(see|sea|si)\b", " c "),
        (r"\b(bee|be)\b", " b "),
        (r"\b(eh|hey|aye|a)\b", " a "),
        (r"\b(dee|the)\b", " d "),
        (r"\b(ee|e)\b", " e "),
        (r"\b(eff|if)\b", " f "),
        (r"\b(gee|jee)\b", " g "),
        (r"\b(aitch|age)\b", " h "),
    ]
    for pat, repl in replacements:
        phrase = re.sub(pat, repl, phrase)

    phrase = re.sub(r"\s+", " ", phrase).strip()
    # Join separated file + rank like "e 4" -> "e4", "g 2" -> "g2"
    phrase = re.sub(r"\b([a-h])\s+([1-8])\b", r"\1\2", phrase)

    tokens = phrase.split()
    piece_type = None
    if tokens and tokens[0] in ("king", "queen", "rook", "bishop", "knight", "pawn"):
        piece_map = {
            "king": chess.KING,
            "queen": chess.QUEEN,
            "rook": chess.ROOK,
            "bishop": chess.BISHOP,
            "knight": chess.KNIGHT,
            "pawn": chess.PAWN,
        }
        piece_type = piece_map[tokens[0]]
        tokens = tokens[1:]

    promo_type = None
    if "promotes" in tokens:
        p_idx = tokens.index("promotes")
        after_promo = " ".join(tokens[p_idx + 1:])
        for p_word, p_const in (
            ("queen", chess.QUEEN),
            ("rook", chess.ROOK),
            ("bishop", chess.BISHOP),
            ("knight", chess.KNIGHT),
        ):
            if p_word in after_promo:
                promo_type = p_const
        tokens = tokens[:p_idx]

    is_capture = "takes" in tokens
    square_tokens = [t for t in tokens if re.fullmatch(r"[a-h][1-8]", t)]
    file_tokens = [t for t in tokens if re.fullmatch(r"[a-h]", t)]
    rank_tokens = [t for t in tokens if re.fullmatch(r"[1-8]", t)]

    if not square_tokens:
        return None

    # If two squares are given (e.g. "e2 e4" or "knight g1 f3"), treat first as from-sq and second as to-sq
    from_sq = None
    if len(square_tokens) >= 2:
        try:
            from_sq = chess.parse_square(square_tokens[0])
            to_sq = chess.parse_square(square_tokens[1])
        except ValueError:
            return None
    else:
        try:
            to_sq = chess.parse_square(square_tokens[0])
        except ValueError:
            return None

    # Disambiguation hint (e.g. "knight b d2" -> file 'b')
    disambig_file = None
    disambig_rank = None
    for ft in file_tokens:
        if chess.parse_square(f"{ft}1") != to_sq:
            disambig_file = chess.FILE_NAMES.index(ft)
            break
    for rt in rank_tokens:
        if chess.parse_square(f"a{rt}") != to_sq:
            disambig_rank = int(rt) - 1
            break

    candidates = []
    for mv in board.legal_moves:
        if mv.to_square != to_sq:
            continue
        if from_sq is not None and mv.from_square != from_sq:
            continue
        moving_piece = board.piece_at(mv.from_square)
        if not moving_piece:
            continue

        if piece_type is not None:
            if moving_piece.piece_type != piece_type:
                continue
        else:
            # When no piece name is spoken (like "e4" or "f3"), default to pawn unless no pawn can reach square
            if moving_piece.piece_type != chess.PAWN:
                continue

        if is_capture and not board.is_capture(mv):
            continue

        if disambig_file is not None and chess.square_file(mv.from_square) != disambig_file:
            continue
        if disambig_rank is not None and chess.square_rank(mv.from_square) != disambig_rank:
            continue

        if promo_type is not None and mv.promotion != promo_type:
            continue

        candidates.append(mv)

    if candidates:
        # Prefer non-underpromotion queen if multiple promotion candidates match
        for mv in candidates:
            if mv.promotion == chess.QUEEN:
                return mv
        return candidates[0]

    # Fallback: if no piece word was spoken and no pawn moves there, match any piece moving to that square
    if piece_type is None:
        for mv in board.legal_moves:
            if mv.to_square == to_sq:
                if from_sq is not None and mv.from_square != from_sq:
                    continue
                if promo_type is not None and mv.promotion != promo_type:
                    continue
                return mv

    return None


def describe_move_purpose(board_before, move):
    """Explains what the played move accomplishes right now (defense, control,
    development, check, capture, etc.) rather than predicting future move lines.
    """
    piece = board_before.piece_at(move.from_square)
    if not piece:
        return "Move played."

    piece_names = {
        chess.PAWN: "Pawn",
        chess.KNIGHT: "Knight",
        chess.BISHOP: "Bishop",
        chess.ROOK: "Rook",
        chess.QUEEN: "Queen",
        chess.KING: "King",
    }
    p_name = piece_names.get(piece.piece_type, "Piece")
    from_sq = chess.square_name(move.from_square)
    to_sq = chess.square_name(move.to_square)

    reasons = []

    if board_before.is_capture(move):
        if board_before.is_en_passant(move):
            reasons.append("captures a pawn en passant")
        else:
            captured = board_before.piece_at(move.to_square)
            if captured:
                cap_name = piece_names.get(captured.piece_type, "piece").lower()
                reasons.append(f"captures the {cap_name} on {to_sq}")

    if move.promotion:
        promo_name = piece_names.get(move.promotion, "piece").lower()
        reasons.append(f"promotes to a {promo_name}")

    after = board_before.copy()
    after.push(move)

    if after.is_check():
        reasons.append("delivers check to the opponent's king")

    defended = []
    for sq in chess.SQUARES:
        if sq == move.to_square:
            continue
        target = after.piece_at(sq)
        if target and target.color == piece.color and after.is_attacked_by(piece.color, sq):
            defended.append(f"{piece_names[target.piece_type].lower()} on {chess.square_name(sq)}")
    if defended:
        reasons.append("defends " + ", ".join(defended[:2]))

    attacked = []
    opp_color = not piece.color
    for sq in chess.SQUARES:
        target = after.piece_at(sq)
        if target and target.color == opp_color and after.is_attacked_by(piece.color, sq):
            attacked.append(f"{piece_names[target.piece_type].lower()} on {chess.square_name(sq)}")
    if attacked:
        reasons.append("pressures " + ", ".join(attacked[:2]))

    center_sqs = {chess.D4, chess.E4, chess.D5, chess.E5}
    if move.to_square in center_sqs:
        reasons.append(f"stakes a claim on central square {to_sq}")
    elif piece.piece_type in (chess.KNIGHT, chess.BISHOP):
        home_ranks = {0, 1} if piece.color == chess.WHITE else {6, 7}
        if chess.square_rank(move.from_square) in home_ranks and chess.square_rank(move.to_square) not in home_ranks:
            reasons.append(f"develops the {p_name.lower()} from {from_sq} to {to_sq}")

    if not reasons:
        reasons.append(f"repositions the {p_name.lower()} from {from_sq} to {to_sq}")

    return f"{p_name} ({from_sq}->{to_sq}): " + "; ".join(reasons).capitalize() + "."


def _board_from_pgn_game(pgn_game):
    """Creates a chess.Board starting from the PGN game's custom FEN if set."""
    headers = pgn_game.headers if pgn_game and pgn_game.headers else {}
    fen_val = (headers.get("FEN") or "").strip()
    setup_val = (headers.get("SetUp") or "").strip()
    if fen_val and (setup_val == "1" or fen_val != chess.STARTING_FEN):
        try:
            return chess.Board(fen_val)
        except ValueError:
            pass
    return chess.Board()


class MoveNode:
    """A node in the chess move tree (root has move=None, ply=0)."""

    def __init__(self, node_id, parent=None, move=None, san="", ply=0, explanation="", note=""):
        self.id = node_id
        self.parent = parent
        self.move = move
        self.san = san
        self.ply = ply
        self.explanation = explanation
        self.note = note
        self.children = []

    def path_from_root(self):
        chain = []
        cur = self
        while cur is not None:
            chain.append(cur)
            cur = cur.parent
        chain.reverse()
        return chain


# ---- One long-lived Stockfish process, reused for every request -------------
# (Starting a new engine for every move costs seconds on a small server.)
COLLECTION_SIDES = ("white", "black", "general")
_ENGINE_LOCK = threading.Lock()
_SHARED_ENGINE = {"engine": None, "path": None}


def _close_shared_engine_unlocked():
    eng = _SHARED_ENGINE.get("engine")
    _SHARED_ENGINE["engine"] = None
    _SHARED_ENGINE["path"] = None
    if eng is not None:
        try:
            eng.quit()
        except Exception:
            pass


def run_engine(sf_path, fn):
    """Call fn(engine) on the shared Stockfish process; restart it once if it died."""
    with _ENGINE_LOCK:
        for attempt in (1, 2):
            try:
                if _SHARED_ENGINE["engine"] is None or _SHARED_ENGINE["path"] != sf_path:
                    _close_shared_engine_unlocked()
                    _SHARED_ENGINE["engine"] = chess.engine.SimpleEngine.popen_uci(sf_path)
                    _SHARED_ENGINE["path"] = sf_path
                return fn(_SHARED_ENGINE["engine"])
            except Exception:
                _close_shared_engine_unlocked()
                if attempt == 2:
                    raise


class ChessBoardSession:
    """Manages a branching chess move tree, notes, Stockfish eval, repertoires, and PGN."""

    def __init__(self, stockfish_path=None, username=None):
        self.lock = threading.Lock()
        self._next_node_id = 1
        self.start_fen = chess.STARTING_FEN
        self.root = MoveNode(self._alloc_id(), parent=None, move=None, san="", ply=0)
        self.current_node = self.root
        self.display_board = chess.Board()
        self.version = 1
        self.stockfish_path = stockfish_path or find_stockfish_path()
        self.last_eval = {"label": "0.0", "white_pct": 50, "engine_ready": bool(self.stockfish_path)}
        self.username = username  # fallback owner; per-request user (db.get_request_user) wins
        self.active_repertoire = None
        self.pgn_games = []
        self.current_game_index = None
        self.staged_collection_games = []
        self.free_edit_mode = False
        self.last_reply_san = ""
        self.last_reply_spoken = ""
        self.explored_node_ids = set()

    def _alloc_id(self):
        nid = self._next_node_id
        self._next_node_id += 1
        return f"n{nid}"

    def _mark_current_path_explored_unlocked(self):
        for n in self.current_node.path_from_root():
            if n is not self.root and n.id:
                self.explored_node_ids.add(n.id)

    def _has_unexplored_sibling_branch_unlocked(self):
        cur = self.current_node
        while cur is not None and cur.parent is not None:
            parent = cur.parent
            for child in parent.children:
                if child is not cur and child.id not in self.explored_node_ids:
                    return True
            cur = parent
        return False

    def step_to_next_branch(self):
        """Steps back to the nearest ancestor with an unexplored sibling branch and moves to it."""
        with self.lock:
            self._mark_current_path_explored_unlocked()
            cur = self.current_node
            target_child = None

            while cur is not None and cur.parent is not None:
                parent = cur.parent
                for child in parent.children:
                    if child is not cur and child.id not in self.explored_node_ids:
                        target_child = child
                        break
                if target_child is not None:
                    break
                cur = parent

            if target_child is None:
                self.last_reply_san = ""
                self.last_reply_spoken = ""
                return {
                    "ok": False,
                    "status": "no_more_branches",
                    "message": "All branches explored. Repertoire complete.",
                    "spoken": "All branches explored. Repertoire complete.",
                    "at_branch_end": True,
                }

            self.current_node = target_child
            self._mark_current_path_explored_unlocked()
            self._rebuild_display_board_unlocked()

            move_num = ((target_child.ply - 1) // 2) + 1
            prefix = f"{move_num}." if target_child.ply % 2 == 1 else f"{move_num}..."
            san_display = f"{prefix} {target_child.san}".strip()
            spoken_move = san_to_spoken(target_child.san)
            spoken_msg = f"Next branch: {spoken_move}" if spoken_move else "Next branch"
            ui_msg = f"Next branch: {san_display}"

            at_end = len(self.current_node.children) == 0
            if at_end:
                ui_msg = f"{ui_msg} — branch ended."
                spoken_msg = f"{spoken_msg}. Branch ended."

            self.last_reply_san = san_display
            self.last_reply_spoken = spoken_msg
            self._bump_unlocked()

            return {
                "ok": True,
                "status": "next_branch",
                "message": ui_msg,
                "spoken": spoken_msg,
                "reply_san": san_display,
                "reply_spoken": spoken_msg,
                "at_branch_end": at_end,
            }

    def _new_base_board_unlocked(self):
        if self.start_fen and self.start_fen != chess.STARTING_FEN:
            try:
                return chess.Board(self.start_fen)
            except ValueError:
                pass
        return chess.Board()

    def _rebuild_display_board_unlocked(self):
        board = self._new_base_board_unlocked()
        for node in self.current_node.path_from_root()[1:]:
            if node.move is not None and node.move in board.legal_moves:
                board.push(node.move)
        self.display_board = board

    def _recompute_plies_from_unlocked(self, node):
        if node is None:
            return
        if node.parent is not None:
            node.ply = node.parent.ply + 1
        for child in node.children:
            self._recompute_plies_from_unlocked(child)

    def _bump_unlocked(self):
        self.version += 1

    def _find_node_unlocked(self, node_id, start=None):
        if not node_id:
            return None
        stack = [start or self.root]
        while stack:
            node = stack.pop()
            if node.id == node_id:
                return node
            stack.extend(reversed(node.children))
        return None

    def _contains_node_unlocked(self, ancestor, target):
        if not ancestor or not target:
            return False
        stack = [ancestor]
        while stack:
            cur = stack.pop()
            if cur is target:
                return True
            stack.extend(cur.children)
        return False

    def _detect_side_unlocked(self, path_nodes):
        if path_nodes:
            last_node = path_nodes[-1]
            return "white" if last_node.ply % 2 == 1 else "black"
        return "white" if self.display_board.turn == chess.WHITE else "black"

    def _repertoire_owner(self):
        return db.get_request_user() or self.username

    def _load_repertoire_store_unlocked(self):
        owner = self._repertoire_owner()
        if not owner:
            return {"white": {}, "black": {}, "general": {}}
        try:
            return db.load_repertoire_store(owner)
        except Exception:
            return {"white": {}, "black": {}, "general": {}}

    def _save_repertoire_store_unlocked(self, store):
        owner = self._repertoire_owner()
        if not owner:
            raise PermissionError("Log in to save repertoires.")
        db.save_repertoire_store(owner, store)

    def _normalize_collection_games_unlocked(self, side, name, entry):
        """Returns a normalized list of game dicts stored inside a collection entry,
        each carrying its own `title` and `label`.
        """
        if not isinstance(entry, dict):
            return []

        raw_games = entry.get("games")
        if isinstance(raw_games, list) and raw_games:
            normalized = []
            for idx, g in enumerate(raw_games):
                if not isinstance(g, dict):
                    continue
                pgn_txt = str(g.get("pgn_text") or "").strip()
                moves = list(g.get("moves") or []) if isinstance(g.get("moves"), list) else []
                notes = dict(g.get("notes") or {}) if isinstance(g.get("notes"), dict) else {}
                fen_str = str(g.get("fen") or "").strip()
                move_cnt = int(g.get("move_count") or len(moves))
                game_title = (
                    " ".join(str(g.get("title") or g.get("label") or "").strip().split())
                    or f"Game {idx + 1}"
                )

                if not pgn_txt and (moves or fen_str):
                    pgn_txt = self._pgn_from_uci_list(
                        moves,
                        event_name=game_title,
                        white_name="White",
                        black_name="Black",
                        notes_by_idx=notes,
                        fen_str=fen_str,
                    )

                if pgn_txt or moves or fen_str:
                    normalized.append({
                        "index": len(normalized),
                        "title": game_title,
                        "label": game_title,
                        "event": str(g.get("event") or game_title),
                        "white": str(g.get("white") or "White"),
                        "black": str(g.get("black") or "Black"),
                        "result": str(g.get("result") or "*"),
                        "fen": fen_str,
                        "has_fen": bool(fen_str and fen_str != chess.STARTING_FEN),
                        "move_count": move_cnt,
                        "moves": moves,
                        "notes": notes,
                        "pgn_text": pgn_txt,
                        "flipped": (bool(g.get("flipped")) if isinstance(g.get("flipped"), bool) else None),
                    })
            if normalized:
                return normalized

        moves = list(entry.get("moves") or []) if isinstance(entry.get("moves"), list) else []
        notes = dict(entry.get("notes") or {}) if isinstance(entry.get("notes"), dict) else {}
        fen_str = str(entry.get("fen") or "").strip()
        pgn_txt = str(entry.get("pgn_text") or "").strip()
        fallback_title = name or "Game 1"
        if not pgn_txt and (moves or fen_str):
            pgn_txt = self._pgn_from_uci_list(
                moves,
                event_name=fallback_title,
                white_name="White",
                black_name="Black",
                notes_by_idx=notes,
                fen_str=fen_str,
            )
        if pgn_txt or moves or fen_str:
            return [{
                "index": 0,
                "title": fallback_title,
                "label": fallback_title,
                "event": fallback_title,
                "white": "White",
                "black": "Black",
                "result": "*",
                "fen": fen_str,
                "has_fen": bool(fen_str and fen_str != chess.STARTING_FEN),
                "move_count": len(moves),
                "moves": moves,
                "notes": notes,
                "pgn_text": pgn_txt,
            }]
        return []

    def _pgn_from_uci_list(self, uci_moves, event_name="Chess Studio Line", white_name="White", black_name="Black", notes_by_idx=None, fen_str=""):
        game = chess.pgn.Game()
        game.headers["Event"] = (event_name or "Chess Studio Line").strip() or "Chess Studio Line"
        game.headers["White"] = (white_name or "White").strip() or "White"
        game.headers["Black"] = (black_name or "Black").strip() or "Black"
        game.headers["Result"] = "*"
        board = chess.Board()
        if fen_str and fen_str != chess.STARTING_FEN:
            try:
                board = chess.Board(fen_str)
                game.headers["SetUp"] = "1"
                game.headers["FEN"] = fen_str
            except ValueError:
                board = chess.Board()

        node = game
        notes_map = notes_by_idx or {}
        for idx, uci_str in enumerate(uci_moves, start=1):
            try:
                mv = chess.Move.from_uci(str(uci_str).strip())
            except ValueError:
                break
            if mv not in board.legal_moves:
                break
            node = node.add_variation(mv)
            note_val = notes_map.get(str(idx), "")
            if isinstance(note_val, str) and note_val.strip():
                node.comment = note_val.strip()
            board.push(mv)

        exporter = chess.pgn.StringExporter(headers=True, variations=True, comments=True)
        return game.accept(exporter).strip()

    def list_repertoires(self):
        with self.lock:
            store = self._load_repertoire_store_unlocked()
            out = {"white": [], "black": [], "general": []}
            for side in COLLECTION_SIDES:
                for name, entry in sorted((store.get(side) or {}).items(), key=lambda kv: kv[0].lower()):
                    games = self._normalize_collection_games_unlocked(side, name, entry)
                    total_moves = sum(int(g.get("move_count") or 0) for g in games)
                    out[side].append({
                        "kind": "game" if (isinstance(entry, dict) and entry.get("kind") == "game") else "collection",
                        "name": name,
                        "side": side,
                        "game_count": len(games),
                        "move_count": total_moves,
                        "game_titles": [g.get("title") or g.get("label") or f"Game {i + 1}" for i, g in enumerate(games)],
                    })
            return out

    def _build_pgn_from_node_unlocked(self, start_node, event_name="Chess Studio Line", white_name="White", black_name="Black"):
        game = chess.pgn.Game()
        game.headers["Event"] = (event_name or "Chess Studio Line").strip() or "Chess Studio Line"
        game.headers["White"] = (white_name or "White").strip() or "White"
        game.headers["Black"] = (black_name or "Black").strip() or "Black"
        game.headers["Result"] = self.display_board.result() if self.display_board.is_game_over() else "*"
        if self.start_fen and self.start_fen != chess.STARTING_FEN:
            game.headers["SetUp"] = "1"
            game.headers["FEN"] = self.start_fen

        def attach_children(pgn_parent, tree_node):
            for child in tree_node.children:
                if child.move is None:
                    continue
                var_node = pgn_parent.add_variation(child.move)
                if child.note and child.note.strip():
                    var_node.comment = child.note.strip()
                attach_children(var_node, child)

        attach_children(game, start_node)
        exporter = chess.pgn.StringExporter(headers=True, variations=True, comments=True)
        return game.accept(exporter)

    def _load_parsed_pgn_game_unlocked(self, pgn_game, game_index=None):
        base_board = _board_from_pgn_game(pgn_game)
        self.start_fen = base_board.fen()
        self._next_node_id = 1
        self.root = MoveNode(self._alloc_id(), parent=None, move=None, san="", ply=0)
        added_count = 0

        def build_tree(pgn_node, tree_parent, board_state):
            nonlocal added_count
            for var_pgn in pgn_node.variations:
                move = var_pgn.move
                if move not in board_state.legal_moves:
                    continue
                before = board_state.copy()
                san = board_state.san(move)
                exp = describe_move_purpose(before, move)
                comment = " ".join((var_pgn.comment or "").split())
                child = MoveNode(
                    self._alloc_id(),
                    parent=tree_parent,
                    move=move,
                    san=san,
                    ply=tree_parent.ply + 1,
                    explanation=exp,
                    note=comment,
                )
                tree_parent.children.append(child)
                added_count += 1

                next_board = board_state.copy()
                next_board.push(move)
                build_tree(var_pgn, child, next_board)

        build_tree(pgn_game, self.root, base_board.copy())

        self.current_node = self.root
        self.last_reply_san = ""
        self.last_reply_spoken = ""
        self.explored_node_ids = set()
        self._rebuild_display_board_unlocked()
        if game_index is not None:
            self.current_game_index = game_index
        self._bump_unlocked()
        return added_count

    def _snapshot_current_game_for_collection_unlocked(self, side, collection_name, game_slot_num, game_title="", existing_title=""):
        mainline_nodes = []
        cur = self.root.children[0] if self.root.children else None
        while cur is not None:
            mainline_nodes.append(cur)
            cur = cur.children[0] if cur.children else None

        uci_moves = [n.move.uci() for n in mainline_nodes if n.move is not None]
        notes_by_idx = {
            str(idx): n.note
            for idx, n in enumerate(mainline_nodes, start=1)
            if n.note
        }
        fen_str = self.start_fen if (self.start_fen and self.start_fen != chess.STARTING_FEN) else ""

        clean_title = " ".join((game_title or "").strip().split())
        if not clean_title:
            if existing_title:
                clean_title = existing_title
            else:
                first_san = mainline_nodes[0].san if mainline_nodes else ""
                clean_title = f"{collection_name} ({first_san})" if first_san else f"{collection_name} — Game {game_slot_num}"

        pgn_str = self._build_pgn_from_node_unlocked(
            self.root,
            event_name=clean_title,
            white_name="White",
            black_name="Black",
        ).strip()

        if not pgn_str:
            pgn_str = self._pgn_from_uci_list(
                uci_moves,
                event_name=clean_title,
                white_name="White",
                black_name="Black",
                notes_by_idx=notes_by_idx,
                fen_str=fen_str,
            )

        return {
            "index": game_slot_num - 1,
            "title": clean_title,
            "label": clean_title,
            "event": clean_title,
            "white": "White",
            "black": "Black",
            "result": self.display_board.result() if self.display_board.is_game_over() else "*",
            "fen": fen_str,
            "has_fen": bool(fen_str),
            "move_count": len(uci_moves),
            "moves": uci_moves,
            "notes": notes_by_idx,
            "pgn_text": pgn_str,
            "flipped": bool(getattr(self, "board_flipped", False)),
        }

    def set_free_edit_mode(self, enabled):
        with self.lock:
            self.free_edit_mode = bool(enabled)
            self._bump_unlocked()
            return True, ("Free Edit / Explore enabled." if self.free_edit_mode else "Strict Repertoire mode enabled.")

    def apply_custom_position(self, board_map=None, fen_str="", turn="w"):
        with self.lock:
            new_board = None
            clean_fen = (fen_str or "").strip()
            if clean_fen:
                try:
                    new_board = chess.Board(clean_fen)
                except ValueError as exc:
                    return False, f"Invalid FEN: {exc}"
            else:
                if not isinstance(board_map, dict):
                    return False, "Invalid board position data."
                b = chess.Board.empty()
                white_kings = 0
                black_kings = 0
                for sq_name, sym in board_map.items():
                    if not sym:
                        continue
                    s_str = str(sym).strip()
                    if len(s_str) != 1 or s_str not in chess.PIECE_SYMBOLS:
                        continue
                    try:
                        sq_idx = chess.parse_square(str(sq_name).strip().lower())
                    except ValueError:
                        continue
                    piece_obj = chess.Piece.from_symbol(s_str)
                    if piece_obj.piece_type == chess.KING:
                        if piece_obj.color == chess.WHITE:
                            white_kings += 1
                        else:
                            black_kings += 1
                    b.set_piece_at(sq_idx, piece_obj)

                if white_kings != 1 or black_kings != 1:
                    return False, "Position must include exactly one White king and one Black king."

                b.turn = chess.WHITE if str(turn or "w").strip().lower() != "b" else chess.BLACK

                castling_parts = []
                w_king = b.king(chess.WHITE)
                if w_king == chess.E1:
                    h1_piece = b.piece_at(chess.H1)
                    a1_piece = b.piece_at(chess.A1)
                    if h1_piece and h1_piece.piece_type == chess.ROOK and h1_piece.color == chess.WHITE:
                        castling_parts.append("K")
                    if a1_piece and a1_piece.piece_type == chess.ROOK and a1_piece.color == chess.WHITE:
                        castling_parts.append("Q")
                b_king = b.king(chess.BLACK)
                if b_king == chess.E8:
                    h8_piece = b.piece_at(chess.H8)
                    a8_piece = b.piece_at(chess.A8)
                    if h8_piece and h8_piece.piece_type == chess.ROOK and h8_piece.color == chess.BLACK:
                        castling_parts.append("k")
                    if a8_piece and a8_piece.piece_type == chess.ROOK and a8_piece.color == chess.BLACK:
                        castling_parts.append("q")

                b.castling_rights = chess.BB_EMPTY
                if castling_parts:
                    b.set_castling_fen("".join(castling_parts))
                else:
                    b.set_castling_fen("-")

                if b.was_into_check(not b.turn):
                    return False, "Side not to move cannot already be in check in a valid position."

                new_board = b

            self.start_fen = new_board.fen()
            self._next_node_id = 1
            self.root = MoveNode(self._alloc_id(), parent=None, move=None, san="", ply=0)
            self.current_node = self.root
            self.last_reply_san = ""
            self.last_reply_spoken = ""
            self.explored_node_ids = set()
            self.display_board = new_board.copy()
            self._bump_unlocked()
            return True, "Position updated."

    def save_changes_to_open_game(self, game_title=""):
        with self.lock:
            active = self.active_repertoire
            idx = self.current_game_index
            if not active or not isinstance(active, dict) or idx is None or idx < 0:
                return False, "Open a collection game first, or use Add to Collection / Save Line."

            side = (active.get("side") or "").strip().lower()
            name = (active.get("name") or "").strip()
            if side not in COLLECTION_SIDES or not name:
                return False, "No active collection selected."

            store = self._load_repertoire_store_unlocked()
            entry = store.get(side, {}).get(name)
            if not entry:
                return False, f"Collection '{name}' was not found."

            games = self._normalize_collection_games_unlocked(side, name, entry)
            if idx >= len(games):
                return False, "Active game slot is out of range."

            existing_title = games[idx].get("title") or games[idx].get("label") or f"Game {idx + 1}"
            updated_game = self._snapshot_current_game_for_collection_unlocked(
                side,
                name,
                idx + 1,
                game_title=game_title,
                existing_title=existing_title,
            )
            games[idx] = updated_game

            all_moves = []
            for g in games:
                all_moves.extend(g.get("moves") or [])

            store[side][name] = {
                "side": side,
                "kind": "game" if (isinstance(entry, dict) and entry.get("kind") == "game") else "collection",
                "games": games,
                "moves": all_moves,
                "notes": updated_game.get("notes") or {},
            }
            self._save_repertoire_store_unlocked(store)

            self.pgn_games = [
                dict(g, index=i, label=g["title"])
                for i, g in enumerate(games)
            ]
            self._bump_unlocked()
            return True, f"Saved changes to '{updated_game['title']}' in '{name}'."

    def delete_move_subtree(self, node_id=None):
        with self.lock:
            target = self._find_node_unlocked(node_id) if node_id else self.current_node
            if target is None or target is self.root or target.parent is None:
                return False, "Select a played move to delete."

            parent = target.parent
            if target not in parent.children:
                return False, "Move not found in tree."

            deleted_san = target.san
            if self._contains_node_unlocked(target, self.current_node):
                self.current_node = parent

            parent.children.remove(target)
            for child in parent.children:
                self._recompute_plies_from_unlocked(child)

            self._rebuild_display_board_unlocked()
            self._bump_unlocked()
            return True, f"Deleted move {deleted_san} and its continuation."

    def save_to_side_collection(self, side, name, game_title="", standalone=False):
        clean_side = (side or "").strip().lower()
        clean_name = " ".join((name or "").strip().split())
        clean_game_title = " ".join((game_title or "").strip().split())
        if clean_side not in COLLECTION_SIDES:
            return False, "Choose White, Black or General first."
        if standalone:
            clean_name = clean_game_title or clean_name
        if not clean_name:
            return False, ("Enter a name for the game." if standalone else
                           "Select an existing collection or enter a new collection name.")

        with self.lock:
            has_tree_moves = bool(self.root.children)
            has_custom_fen = bool(self.start_fen and self.start_fen != chess.STARTING_FEN)
            if not has_tree_moves and not has_custom_fen:
                return False, "Play or import moves before saving to a collection."

            store = self._load_repertoire_store_unlocked()
            existing_entry = store[clean_side].get(clean_name)
            if standalone:
                if existing_entry:
                    return False, f"'{clean_name}' already exists in {clean_side.title()}. Choose a different name."
                existing_entry = None
            elif isinstance(existing_entry, dict) and existing_entry.get("kind") == "game":
                return False, f"'{clean_name}' is an individual game, not a collection."
            existing_games = self._normalize_collection_games_unlocked(clean_side, clean_name, existing_entry)

            new_game = self._snapshot_current_game_for_collection_unlocked(
                clean_side,
                clean_name,
                len(existing_games) + 1,
                game_title=clean_game_title,
            )
            existing_games.append(new_game)

            all_moves = []
            for g in existing_games:
                all_moves.extend(g.get("moves") or [])

            store[clean_side][clean_name] = {
                "side": clean_side,
                "kind": "game" if standalone else "collection",
                "games": existing_games,
                "moves": all_moves,
                "notes": new_game.get("notes") or {},
            }
            self._save_repertoire_store_unlocked(store)

            self.active_repertoire = {"side": clean_side, "name": clean_name}
            self.pgn_games = [
                dict(g, index=i, label=g["title"])
                for i, g in enumerate(existing_games)
            ]
            self.current_game_index = len(existing_games) - 1
            if standalone:
                return True, f"Saved game '{clean_name}' to {clean_side.title()}."
            self.staged_collection_games = []
            self._bump_unlocked()

            count = len(existing_games)
            saved_title = new_game["title"]
            return True, f"Saved '{saved_title}' to {clean_side.title()} collection '{clean_name}' ({count} game{'s' if count != 1 else ''})."

    def create_collection(self, side, name, game_title=""):
        """Creates a new collection. If the board has moves, they become its first game;
        otherwise an empty collection is created (games can be added later)."""
        clean_side = (side or "").strip().lower()
        clean_name = " ".join((name or "").strip().split())
        if clean_side not in COLLECTION_SIDES:
            return False, "Choose White, Black or General first."
        if not clean_name:
            return False, "Enter a name for the new collection."
        with self.lock:
            store = self._load_repertoire_store_unlocked()
            if clean_name in (store.get(clean_side) or {}):
                return False, f"'{clean_name}' already exists in {clean_side.title()}. Use Save Game / Line to add to it."
            has_moves = bool(self.root.children) or bool(self.start_fen and self.start_fen != chess.STARTING_FEN)
            if not has_moves:
                store.setdefault(clean_side, {})[clean_name] = {
                    "side": clean_side, "kind": "collection", "games": [], "moves": [], "notes": {},
                }
                self._save_repertoire_store_unlocked(store)
                self._bump_unlocked()
                return True, f"Created empty {clean_side.title()} collection '{clean_name}'."
        return self.save_to_side_collection(clean_side, clean_name, game_title=game_title or "")

    def save_entire_pgn_collection(self, side, name):
        """Saves all games currently loaded in self.pgn_games at once into a side collection."""
        clean_side = (side or "").strip().lower()
        clean_name = " ".join((name or "").strip().split())
        if clean_side not in COLLECTION_SIDES:
            return False, "Choose White, Black or General first."
        if not clean_name:
            return False, "Select an existing collection or enter a new collection name."

        with self.lock:
            if not self.pgn_games:
                return False, "Import a PGN collection first."

            store = self._load_repertoire_store_unlocked()
            existing_entry = store[clean_side].get(clean_name)
            if isinstance(existing_entry, dict) and existing_entry.get("kind") == "game":
                return False, f"'{clean_name}' is an individual game, not a collection."
            existing_games = self._normalize_collection_games_unlocked(clean_side, clean_name, existing_entry)

            added_games = []
            for offset, g in enumerate(self.pgn_games):
                slot_num = len(existing_games) + offset + 1
                pgn_txt = str(g.get("pgn_text") or "").strip()
                fen_str = str(g.get("fen") or "").strip()
                raw_title = " ".join(str(g.get("title") or g.get("label") or "").strip().split())
                game_title = raw_title or f"{clean_name} — Game {slot_num}"

                uci_moves = list(g.get("moves") or []) if isinstance(g.get("moves"), list) else []
                notes_by_idx = dict(g.get("notes") or {}) if isinstance(g.get("notes"), dict) else {}

                if pgn_txt and not uci_moves:
                    try:
                        parsed = chess.pgn.read_game(io.StringIO(pgn_txt))
                    except Exception:
                        parsed = None
                    if parsed is not None:
                        board = _board_from_pgn_game(parsed)
                        if not fen_str and board.fen() != chess.STARTING_FEN:
                            fen_str = board.fen()
                        node = parsed
                        idx = 0
                        while node.variations:
                            next_node = node.variations[0]
                            mv = next_node.move
                            if mv not in board.legal_moves:
                                break
                            idx += 1
                            uci_moves.append(mv.uci())
                            if next_node.comment and next_node.comment.strip():
                                notes_by_idx[str(idx)] = " ".join(next_node.comment.split())
                            board.push(mv)
                            node = next_node

                if not pgn_txt and (uci_moves or fen_str):
                    pgn_txt = self._pgn_from_uci_list(
                        uci_moves,
                        event_name=game_title,
                        white_name=str(g.get("white") or "White"),
                        black_name=str(g.get("black") or "Black"),
                        notes_by_idx=notes_by_idx,
                        fen_str=fen_str,
                    )

                added_games.append({
                    "index": slot_num - 1,
                    "title": game_title,
                    "label": game_title,
                    "event": str(g.get("event") or game_title),
                    "white": str(g.get("white") or "White"),
                    "black": str(g.get("black") or "Black"),
                    "result": str(g.get("result") or "*"),
                    "fen": fen_str,
                    "has_fen": bool(fen_str and fen_str != chess.STARTING_FEN),
                    "move_count": len(uci_moves) or int(g.get("move_count") or 0),
                    "moves": uci_moves,
                    "notes": notes_by_idx,
                    "pgn_text": pgn_txt,
                })

            combined_games = existing_games + added_games
            all_moves = []
            for g in combined_games:
                all_moves.extend(g.get("moves") or [])

            last_notes = combined_games[-1].get("notes") or {} if combined_games else {}
            store[clean_side][clean_name] = {
                "side": clean_side,
                "kind": "collection",
                "games": combined_games,
                "moves": all_moves,
                "notes": last_notes,
            }
            self._save_repertoire_store_unlocked(store)

            self.active_repertoire = {"side": clean_side, "name": clean_name}
            self.pgn_games = [
                dict(g, index=i, label=g["title"])
                for i, g in enumerate(combined_games)
            ]
            if self.current_game_index is None or self.current_game_index >= len(self.pgn_games):
                self.current_game_index = 0
            self.staged_collection_games = []
            self._bump_unlocked()

            saved_cnt = len(added_games)
            total_cnt = len(combined_games)
            return True, (
                f"Saved all {saved_cnt} game{'s' if saved_cnt != 1 else ''} to "
                f"{clean_side.title()} collection '{clean_name}' ({total_cnt} total)."
            )

    def add_current_game_to_collection(self, side=None, name=None, game_title=None, standalone=False):
        if side or name or standalone:
            return self.save_to_side_collection(side or "white", name or "", game_title=game_title or "", standalone=bool(standalone))

        with self.lock:
            pgn_str = self._build_pgn_from_node_unlocked(self.root).strip()
            if not pgn_str or not self.root.children:
                return False, "Play or import moves before adding to collection."

            main_end = self.root
            move_count = 0
            while main_end.children:
                main_end = main_end.children[0]
                move_count += 1

            idx = len(self.staged_collection_games)
            title_val = " ".join((game_title or "").strip().split()) or f"Game {idx + 1}"
            entry = {
                "index": idx,
                "title": title_val,
                "label": title_val,
                "event": title_val,
                "white": "White",
                "black": "Black",
                "result": "*",
                "fen": self.start_fen if self.start_fen != chess.STARTING_FEN else "",
                "has_fen": bool(self.start_fen and self.start_fen != chess.STARTING_FEN),
                "move_count": move_count,
                "pgn_text": pgn_str,
            }
            self.staged_collection_games.append(entry)
            self.pgn_games = [dict(g, index=i, label=g["title"]) for i, g in enumerate(self.staged_collection_games)]
            self.current_game_index = idx
            self._bump_unlocked()
            return True, f"Added '{title_val}' to collection ({len(self.staged_collection_games)} game(s) staged)."

    def save_repertoire(self, side, name, game_title=""):
        return self.save_to_side_collection(side, name, game_title=game_title)

    def load_repertoire(self, side, name):
        clean_side = (side or "").strip().lower()
        clean_name = (name or "").strip()
        if clean_side not in COLLECTION_SIDES or not clean_name:
            return False, "Invalid collection selection."

        with self.lock:
            store = self._load_repertoire_store_unlocked()
            entry = store.get(clean_side, {}).get(clean_name)
            if not entry:
                return False, f"Collection '{clean_name}' not found."

            games = self._normalize_collection_games_unlocked(clean_side, clean_name, entry)
            if not games:
                return False, f"Collection '{clean_name}' has no games."

            self.pgn_games = [
                dict(g, index=i, label=g["title"])
                for i, g in enumerate(games)
            ]
            self.staged_collection_games = []
            self.active_repertoire = {"side": clean_side, "name": clean_name}

            first_game = self.pgn_games[0]
            parsed = chess.pgn.read_game(io.StringIO(first_game["pgn_text"]))
            if parsed is not None:
                self._load_parsed_pgn_game_unlocked(parsed, game_index=0)
            else:
                self.start_fen = chess.STARTING_FEN
                self._next_node_id = 1
                self.root = MoveNode(self._alloc_id(), parent=None, move=None, san="", ply=0)
                board = chess.Board()
                parent = self.root
                raw_notes = first_game.get("notes") or {}
                for idx, uci_str in enumerate(first_game.get("moves") or [], start=1):
                    try:
                        mv = chess.Move.from_uci(uci_str)
                    except ValueError:
                        break
                    if mv not in board.legal_moves:
                        break
                    before = board.copy()
                    san = board.san(mv)
                    exp = describe_move_purpose(before, mv)
                    note = raw_notes.get(str(idx), "")
                    child = MoveNode(
                        self._alloc_id(),
                        parent=parent,
                        move=mv,
                        san=san,
                        ply=parent.ply + 1,
                        explanation=exp,
                        note=note.strip() if isinstance(note, str) else "",
                    )
                    parent.children.append(child)
                    parent = child
                    board.push(mv)
                self.current_node = self.root
                self.last_reply_san = ""
                self.last_reply_spoken = ""
                self.explored_node_ids = set()
                self._rebuild_display_board_unlocked()
                self.current_game_index = 0
                self._bump_unlocked()

            if len(self.pgn_games) > 1:
                return True, f"Loaded '{clean_name}' ({len(self.pgn_games)} games — '{first_game['title']}')."
            return True, f"Loaded '{first_game['title']}' from '{clean_name}'."

    def move_collection(self, from_side, name, to_side):
        from_side = (from_side or "").strip().lower()
        to_side = (to_side or "").strip().lower()
        name = " ".join((name or "").strip().split())
        if from_side not in COLLECTION_SIDES or to_side not in COLLECTION_SIDES or from_side == to_side or not name:
            return False, "Choose a collection and a different side to move it to."
        with self.lock:
            store = self._load_repertoire_store_unlocked()
            entry = store.get(from_side, {}).get(name)
            if entry is None:
                return False, "Collection not found."
            if name in store[to_side]:
                return False, f"A {to_side.title()} collection named '{name}' already exists. Rename one first."
            entry = dict(entry)
            entry["side"] = to_side
            del store[from_side][name]
            store[to_side][name] = entry
            self._save_repertoire_store_unlocked(store)
            if self.active_repertoire and self.active_repertoire.get("side") == from_side and self.active_repertoire.get("name") == name:
                self.active_repertoire = {"side": to_side, "name": name}
            self._bump_unlocked()
            return True, f"Moved '{name}' to {to_side.title()}."

    def delete_repertoire(self, side, name):
        clean_side = (side or "").strip().lower()
        clean_name = (name or "").strip()
        if clean_side not in COLLECTION_SIDES or not clean_name:
            return False, "Invalid collection selection."

        with self.lock:
            store = self._load_repertoire_store_unlocked()
            if clean_name not in store.get(clean_side, {}):
                return False, f"Collection '{clean_name}' not found."
            del store[clean_side][clean_name]
            self._save_repertoire_store_unlocked(store)
            if self.active_repertoire and self.active_repertoire.get("side") == clean_side and self.active_repertoire.get("name") == clean_name:
                self.active_repertoire = None
                self.pgn_games = []
                self.current_game_index = None
            self._bump_unlocked()
            return True, f"Deleted {clean_side.title()} collection '{clean_name}'."

    def export_pgn(self, event_name="Chess Studio Line", white_name="White", black_name="Black"):
        with self.lock:
            return self._build_pgn_from_node_unlocked(
                self.root,
                event_name=event_name,
                white_name=white_name,
                black_name=black_name,
            )

    def export_collection_pgn(self):
        with self.lock:
            if self.staged_collection_games:
                chunks = [
                    str(g.get("pgn_text") or "").strip()
                    for g in self.staged_collection_games
                    if str(g.get("pgn_text") or "").strip()
                ]
                return "\n\n".join(chunks)

            active = self.active_repertoire
            if active and isinstance(active, dict):
                side = (active.get("side") or "").strip().lower()
                name = (active.get("name") or "").strip()
                if side in COLLECTION_SIDES and name:
                    store = self._load_repertoire_store_unlocked()
                    entry = store.get(side, {}).get(name)
                    if entry:
                        games = self._normalize_collection_games_unlocked(side, name, entry)
                        cur_idx = self.current_game_index
                        chunks = []
                        for i, g in enumerate(games):
                            if cur_idx is not None and i == cur_idx:
                                cur_pgn = self._build_pgn_from_node_unlocked(
                                    self.root,
                                    event_name=g.get("title") or g.get("label") or f"Game {i + 1}",
                                    white_name=g.get("white") or "White",
                                    black_name=g.get("black") or "Black",
                                ).strip()
                                if cur_pgn:
                                    chunks.append(cur_pgn)
                                    continue
                            pgn_txt = str(g.get("pgn_text") or "").strip()
                            if not pgn_txt:
                                pgn_txt = self._pgn_from_uci_list(
                                    g.get("moves") or [],
                                    event_name=g.get("title") or g.get("label") or f"Game {i + 1}",
                                    white_name=g.get("white") or "White",
                                    black_name=g.get("black") or "Black",
                                    notes_by_idx=g.get("notes") or {},
                                    fen_str=g.get("fen") or "",
                                ).strip()
                            if pgn_txt:
                                chunks.append(pgn_txt)
                        if chunks:
                            return "\n\n".join(chunks)

            if self.pgn_games:
                cur_idx = self.current_game_index
                chunks = []
                for i, g in enumerate(self.pgn_games):
                    if cur_idx is not None and i == cur_idx:
                        cur_pgn = self._build_pgn_from_node_unlocked(
                            self.root,
                            event_name=g.get("title") or g.get("label") or f"Game {i + 1}",
                            white_name=g.get("white") or "White",
                            black_name=g.get("black") or "Black",
                        ).strip()
                        if cur_pgn:
                            chunks.append(cur_pgn)
                            continue
                    pgn_txt = str(g.get("pgn_text") or "").strip()
                    if pgn_txt:
                        chunks.append(pgn_txt)
                if chunks:
                    return "\n\n".join(chunks)

            return self._build_pgn_from_node_unlocked(self.root)

    def import_pgn(self, pgn_text):
        cleaned = (pgn_text or "").strip()
        if not cleaned:
            return False, "Paste or choose a PGN first."

        with self.lock:
            parsed_games = []
            io_buf = io.StringIO(cleaned)
            try:
                while True:
                    start_pos = io_buf.tell()
                    g = chess.pgn.read_game(io_buf)
                    if g is None:
                        break
                    end_pos = io_buf.tell()
                    raw_chunk = cleaned[start_pos:end_pos].strip()

                    has_moves = len(list(g.mainline_moves())) > 0
                    has_custom_fen = bool((g.headers.get("FEN") or "").strip())
                    if has_moves or has_custom_fen or len(parsed_games) == 0:
                        parsed_games.append((g, raw_chunk))
            except Exception as exc:
                return False, f"Could not parse PGN: {exc}"

            if not parsed_games:
                return False, "No valid PGN game found."

            exporter = chess.pgn.StringExporter(headers=True, variations=True, comments=True)
            collection_entries = []
            for idx, (g, raw_chunk) in enumerate(parsed_games):
                white = (g.headers.get("White") or "White").strip() or "White"
                black = (g.headers.get("Black") or "Black").strip() or "Black"
                event = (g.headers.get("Event") or "").strip()
                result = (g.headers.get("Result") or "*").strip() or "*"
                fen_str = (g.headers.get("FEN") or "").strip()
                move_count = len(list(g.mainline_moves()))

                if event and event.lower() not in ("live chess", "chess studio line", "?"):
                    game_title = event
                elif white != "White" or black != "Black":
                    game_title = f"{white} vs {black}"
                else:
                    game_title = f"Game {idx + 1}"

                pgn_payload = raw_chunk if raw_chunk else g.accept(exporter)
                collection_entries.append({
                    "index": idx,
                    "title": game_title,
                    "label": game_title,
                    "event": event or game_title,
                    "white": white,
                    "black": black,
                    "result": result,
                    "fen": fen_str,
                    "has_fen": bool(fen_str),
                    "move_count": move_count,
                    "pgn_text": pgn_payload,
                })

            self.pgn_games = collection_entries
            self.staged_collection_games = []
            self.active_repertoire = None
            added_count = self._load_parsed_pgn_game_unlocked(parsed_games[0][0], game_index=0)

            if len(collection_entries) > 1:
                return True, f"Imported {len(collection_entries)} games ('{collection_entries[0]['title']}' loaded)."
            if added_count == 0 and not self.pgn_games[0]["has_fen"]:
                return False, "PGN had no legal moves to import."
            return True, f"Imported '{collection_entries[0]['title']}' ({added_count} moves)."

    def select_pgn_game(self, game_index):
        with self.lock:
            try:
                idx = int(game_index)
            except (TypeError, ValueError):
                return False, "Invalid game index."

            if idx < 0 or idx >= len(self.pgn_games):
                return False, "Game not found in collection."

            entry = self.pgn_games[idx]
            try:
                parsed = chess.pgn.read_game(io.StringIO(entry["pgn_text"]))
            except Exception as exc:
                return False, f"Could not load game {idx + 1}: {exc}"

            if parsed is None:
                return False, f"Could not read game {idx + 1}."

            self._load_parsed_pgn_game_unlocked(parsed, game_index=idx)
            game_title = entry.get("title") or entry.get("label") or f"Game {idx + 1}"
            return True, f"Loaded '{game_title}' ({idx + 1} of {len(self.pgn_games)})."

    def _score_to_eval_dict(self, score_obj, turn):
        if score_obj is None:
            return {"label": "0.0", "white_pct": 50, "engine_ready": bool(self.stockfish_path)}

        pov = score_obj.white()
        if pov.is_mate():
            mate_in = pov.mate()
            if mate_in is None:
                return {"label": "M", "white_pct": 50, "engine_ready": True}
            white_pct = 100 if mate_in > 0 else 0
            label = f"M{abs(mate_in)}" if mate_in > 0 else f"-M{abs(mate_in)}"
            return {"label": label, "white_pct": white_pct, "engine_ready": True}

        cp = pov.score(mate_score=10000)
        if cp is None:
            return {"label": "0.0", "white_pct": 50, "engine_ready": True}

        white_pct = round(100 / (1 + math.exp(-cp / 240.0)))
        white_pct = max(3, min(97, white_pct))
        pawns = cp / 100.0
        sign = "+" if pawns > 0 else ""
        return {"label": f"{sign}{pawns:.1f}", "white_pct": white_pct, "engine_ready": True}

    def evaluate_position(self, depth=12, movetime=0.15):
        with self.lock:
            board_copy = self.display_board.copy()
            sf_path = self.stockfish_path

        if not sf_path:
            eval_data = {"label": "No SF", "white_pct": 50, "engine_ready": False}
            with self.lock:
                self.last_eval = eval_data
            return eval_data

        try:
            info = run_engine(sf_path, lambda eng: eng.analyse(board_copy, chess.engine.Limit(depth=depth, time=movetime)))
            eval_data = self._score_to_eval_dict(info.get("score"), board_copy.turn)
        except Exception:
            eval_data = {"label": "Err", "white_pct": 50, "engine_ready": False}

        with self.lock:
            self.last_eval = eval_data
        return eval_data

    def play_move(self, move_uci):
        with self.lock:
            move = parse_spoken_or_san_to_move(self.display_board, move_uci)
            if move is None or move not in self.display_board.legal_moves:
                return False

            for child in self.current_node.children:
                if child.move == move:
                    self.current_node = child
                    self._mark_current_path_explored_unlocked()
                    self._rebuild_display_board_unlocked()
                    self._bump_unlocked()
                    return True

            san = self.display_board.san(move)
            explanation = describe_move_purpose(self.display_board, move)
            new_node = MoveNode(
                self._alloc_id(),
                parent=self.current_node,
                move=move,
                san=san,
                ply=self.current_node.ply + 1,
                explanation=explanation,
                note="",
            )
            self.current_node.children.append(new_node)
            self.current_node = new_node
            self._mark_current_path_explored_unlocked()
            self._rebuild_display_board_unlocked()
            self._bump_unlocked()
            return True

    def trigger_auto_response_from_current_position(self):
        """Triggers a repertoire reply immediately from the current board position
        when Auto Response is switched on, without requiring a new move first.
        """
        with self.lock:
            self.last_reply_san = ""
            self.last_reply_spoken = ""

            if self.display_board.is_game_over():
                return {
                    "ok": False,
                    "status": "game_over",
                    "message": "",
                    "reply_san": "",
                    "reply_spoken": "",
                    "at_branch_end": True,
                    "has_more_branches": self._has_unexplored_sibling_branch_unlocked(),
                }

            valid_replies = [
                c for c in self.current_node.children
                if c.move is not None and c.move in self.display_board.legal_moves
            ]

            if not valid_replies:
                at_branch_end = len(self.current_node.children) == 0
                has_more_branches = self._has_unexplored_sibling_branch_unlocked()
                msg = ""
                spoken = ""
                if at_branch_end and self.current_node is not self.root:
                    is_main_line = (
                        self.current_node.parent is not None
                        and len(self.current_node.parent.children) > 0
                        and self.current_node.parent.children[0] is self.current_node
                    )
                    line_label = "Main branch" if is_main_line else "Branch"
                    if has_more_branches:
                        msg = f"{line_label} ended. Say 'next branch' to continue."
                        spoken = f"{line_label} ended. Say next branch to continue."
                    else:
                        msg = f"{line_label} ended. No more branches left."
                        spoken = f"{line_label} ended. No more branches left."

                self.last_reply_spoken = spoken
                return {
                    "ok": False,
                    "status": "no_reply_here",
                    "message": msg,
                    "reply_san": "",
                    "reply_spoken": spoken,
                    "at_branch_end": at_branch_end,
                    "has_more_branches": has_more_branches,
                }

            unexplored_replies = [c for c in valid_replies if c.id not in self.explored_node_ids]
            reply_child = random.choice(unexplored_replies or valid_replies)
            reply_san = reply_child.san
            self.current_node = reply_child
            self._mark_current_path_explored_unlocked()
            self._rebuild_display_board_unlocked()

            self.last_reply_san = reply_san
            self.last_reply_spoken = san_to_spoken(reply_san)
            reply_msg = f"Repertoire reply: {reply_san}"

            at_branch_end = len(self.current_node.children) == 0
            has_more_branches = self._has_unexplored_sibling_branch_unlocked()
            end_msg = ""
            end_spoken = ""

            if at_branch_end:
                is_main_line = (
                    self.current_node.parent is not None
                    and len(self.current_node.parent.children) > 0
                    and self.current_node.parent.children[0] is self.current_node
                )
                line_label = "Main branch" if is_main_line else "Branch"
                if has_more_branches:
                    end_msg = f"{line_label} ended. Say 'next branch' to continue."
                    end_spoken = f"{line_label} ended. Say next branch to continue."
                else:
                    end_msg = f"{line_label} ended. No more branches left."
                    end_spoken = f"{line_label} ended. No more branches left."

                reply_msg = f"{reply_msg} — {end_msg}"
                self.last_reply_spoken = (
                    f"{self.last_reply_spoken}. {end_spoken}"
                    if self.last_reply_spoken else end_spoken
                )

            self._bump_unlocked()
            return {
                "ok": True,
                "status": "ok",
                "message": reply_msg,
                "reply_san": self.last_reply_san,
                "reply_spoken": self.last_reply_spoken,
                "at_branch_end": at_branch_end,
                "has_more_branches": has_more_branches,
            }

    def practice_repertoire_move(self, move_uci, auto_reply=False):
        with self.lock:
            self.last_reply_san = ""
            self.last_reply_spoken = ""

            if not move_uci:
                return {"ok": False, "status": "illegal", "message": "No move provided."}

            move = parse_spoken_or_san_to_move(self.display_board, move_uci)
            if move is None:
                return {"ok": False, "status": "illegal", "message": "Could not understand move."}

            if move not in self.display_board.legal_moves:
                return {"ok": False, "status": "illegal", "message": "Illegal move."}

            matched_child = next((child for child in self.current_node.children if child.move == move), None)

            if matched_child is None and self.free_edit_mode:
                san = self.display_board.san(move)
                explanation = describe_move_purpose(self.display_board, move)
                matched_child = MoveNode(
                    self._alloc_id(),
                    parent=self.current_node,
                    move=move,
                    san=san,
                    ply=self.current_node.ply + 1,
                    explanation=explanation,
                    note="",
                )
                self.current_node.children.append(matched_child)

            if matched_child is None:
                return {
                    "ok": False,
                    "status": "out_of_repertoire",
                    "message": "Not in repertoire",
                    "revert_from": chess.square_name(move.from_square),
                    "revert_to": chess.square_name(move.to_square),
                }

            self.current_node = matched_child
            self._mark_current_path_explored_unlocked()
            self._rebuild_display_board_unlocked()

            reply_msg = ""
            if auto_reply and self.current_node.children:
                valid_replies = [
                    c for c in self.current_node.children
                    if c.move is not None and c.move in self.display_board.legal_moves
                ]
                if valid_replies:
                    unexplored_replies = [c for c in valid_replies if c.id not in self.explored_node_ids]
                    reply_child = random.choice(unexplored_replies or valid_replies)
                    reply_san = reply_child.san
                    self.current_node = reply_child
                    self._mark_current_path_explored_unlocked()
                    self._rebuild_display_board_unlocked()
                    self.last_reply_san = reply_san
                    self.last_reply_spoken = san_to_spoken(reply_san)
                    reply_msg = f"Repertoire reply: {reply_san}"

            at_branch_end = len(self.current_node.children) == 0
            has_more_branches = self._has_unexplored_sibling_branch_unlocked()
            end_msg = ""
            end_spoken = ""

            if at_branch_end:
                is_main_line = (
                    self.current_node.parent is not None
                    and len(self.current_node.parent.children) > 0
                    and self.current_node.parent.children[0] is self.current_node
                )
                line_label = "Main branch" if is_main_line else "Branch"
                if has_more_branches:
                    end_msg = f"{line_label} ended. Say 'next branch' to continue."
                    end_spoken = f"{line_label} ended. Say next branch to continue."
                else:
                    end_msg = f"{line_label} ended. No more branches left."
                    end_spoken = f"{line_label} ended. No more branches left."

                if reply_msg:
                    reply_msg = f"{reply_msg} — {end_msg}"
                else:
                    reply_msg = end_msg

                if self.last_reply_spoken:
                    self.last_reply_spoken = f"{self.last_reply_spoken}. {end_spoken}"
                else:
                    self.last_reply_spoken = end_spoken

            self._bump_unlocked()
            return {
                "ok": True,
                "status": "ok",
                "message": reply_msg,
                "reply_san": self.last_reply_san,
                "reply_spoken": self.last_reply_spoken,
                "at_branch_end": at_branch_end,
                "has_more_branches": has_more_branches,
            }

    def promote_branch(self, node_id):
        with self.lock:
            target = self._find_node_unlocked(node_id)
            if not target or not target.parent:
                return False
            siblings = target.parent.children
            if target in siblings and siblings[0] is not target:
                siblings.remove(target)
                siblings.insert(0, target)
                self._bump_unlocked()
            return True

    def play_stockfish_move(self, depth=12, movetime=0.25):
        with self.lock:
            if self.display_board.is_game_over():
                return False
            board_copy = self.display_board.copy()
            sf_path = self.stockfish_path

        if not sf_path:
            return False

        try:
            result = run_engine(sf_path, lambda eng: eng.play(board_copy, chess.engine.Limit(depth=depth, time=movetime)))
            best_move = result.move
        except Exception:
            return False

        if not best_move:
            return False
        return self.play_move(best_move.uci())

    def save_current_note(self, note_text):
        with self.lock:
            if self.current_node is self.root:
                return False, "Select a move first to attach a note."
            cleaned = (note_text or "").strip()
            self.current_node.note = cleaned
            self._bump_unlocked()
            return True, "Note saved."

    def step_backward(self):
        with self.lock:
            if self.current_node.parent is not None:
                self.current_node = self.current_node.parent
                self._rebuild_display_board_unlocked()
                self._bump_unlocked()
                return True
            return False

    def step_forward(self):
        with self.lock:
            if self.current_node.children:
                self.current_node = self.current_node.children[0]
                self._mark_current_path_explored_unlocked()
                self._rebuild_display_board_unlocked()
                self._bump_unlocked()
                return True
            return False

    def jump_to_start(self):
        with self.lock:
            if self.current_node is not self.root:
                self.current_node = self.root
                self._rebuild_display_board_unlocked()
                self._bump_unlocked()
            return True

    def jump_to_end(self):
        with self.lock:
            cur = self.current_node
            while cur.children:
                cur = cur.children[0]
            if cur is not self.current_node:
                self.current_node = cur
                self._mark_current_path_explored_unlocked()
                self._rebuild_display_board_unlocked()
                self._bump_unlocked()
            return True

    def jump_to_node(self, node_id):
        with self.lock:
            target = self._find_node_unlocked(node_id)
            if not target:
                return False
            self.current_node = target
            self._mark_current_path_explored_unlocked()
            self._rebuild_display_board_unlocked()
            self._bump_unlocked()
            return True

    def jump_to_index(self, target_index):
        with self.lock:
            try:
                idx = int(target_index)
            except (TypeError, ValueError):
                return False
            if idx <= 0:
                self.current_node = self.root
                self._rebuild_display_board_unlocked()
                self._bump_unlocked()
                return True

            active_path = self.current_node.path_from_root()
            if idx < len(active_path):
                self.current_node = active_path[idx]
                self._mark_current_path_explored_unlocked()
                self._rebuild_display_board_unlocked()
                self._bump_unlocked()
                return True

            cur = active_path[-1]
            while cur.ply < idx and cur.children:
                cur = cur.children[0]
            self.current_node = cur
            self._mark_current_path_explored_unlocked()
            self._rebuild_display_board_unlocked()
            self._bump_unlocked()
            return True

    def reset_board(self):
        with self.lock:
            self.start_fen = chess.STARTING_FEN
            self._next_node_id = 1
            self.root = MoveNode(self._alloc_id(), parent=None, move=None, san="", ply=0)
            self.current_node = self.root
            self.display_board = chess.Board()
            self.active_repertoire = None
            self.pgn_games = []
            self.current_game_index = None
            self.staged_collection_games = []
            self.free_edit_mode = False
            self.last_reply_san = ""
            self.last_reply_spoken = ""
            self.explored_node_ids = set()
            self.last_eval = {"label": "0.0", "white_pct": 50, "engine_ready": bool(self.stockfish_path)}
            self._bump_unlocked()
            return True

    def _serialize_tree(self):
        def collect_line(start_child, branch_level=0):
            nodes = []
            cur = start_child
            while cur is not None:
                ply = cur.ply
                child_branches = []
                if len(cur.children) > 1:
                    for alt in cur.children[1:]:
                        child_branches.append(collect_line(alt, branch_level=branch_level + 1))

                nodes.append({
                    "id": cur.id,
                    "parent_id": cur.parent.id if cur.parent else None,
                    "ply": ply,
                    "move_num": ((ply - 1) // 2) + 1,
                    "color": "w" if ply % 2 == 1 else "b",
                    "san": cur.san,
                    "uci": cur.move.uci() if cur.move else "",
                    "branch_level": branch_level,
                    "note": cur.note,
                    "explanation": cur.explanation,
                    "branches": child_branches,
                })
                cur = cur.children[0] if cur.children else None

            return {
                "start_id": nodes[0]["id"] if nodes else None,
                "branch_level": branch_level,
                "nodes": nodes,
            }

        main_line = collect_line(self.root.children[0], branch_level=0) if self.root.children else {
            "start_id": None,
            "branch_level": 0,
            "nodes": [],
        }
        root_branches = [collect_line(alt, branch_level=1) for alt in self.root.children[1:]]

        flat = []

        def flatten_line(line_obj, is_alt=False):
            for n in line_obj["nodes"]:
                flat.append({
                    "id": n["id"],
                    "parent_id": n["parent_id"],
                    "ply": n["ply"],
                    "move_num": n["move_num"],
                    "color": n["color"],
                    "san": n["san"],
                    "uci": n["uci"],
                    "branch_level": n["branch_level"],
                    "is_alt": is_alt,
                    "note": n["note"],
                    "explanation": n["explanation"],
                })
                for sub in n["branches"]:
                    flatten_line(sub, is_alt=True)

        flatten_line(main_line, is_alt=False)
        for rb in root_branches:
            flatten_line(rb, is_alt=True)

        return {
            "main_line": main_line,
            "root_branches": root_branches,
            "flat": flat,
        }

    def get_active_line_history(self):
        path = self.current_node.path_from_root()[1:]
        items = []
        for idx, node in enumerate(path):
            ply = idx + 1
            items.append({
                "id": node.id,
                "index": ply,
                "ply": ply,
                "move_num": (idx // 2) + 1,
                "color": "w" if idx % 2 == 0 else "b",
                "san": node.san,
                "uci": node.move.uci() if node.move else "",
                "note": node.note,
                "explanation": node.explanation,
            })
        return items

    def get_last_move_squares(self):
        if self.current_node.move is not None:
            mv = self.current_node.move
            return [
                chess.square_name(mv.from_square),
                chess.square_name(mv.to_square),
            ]
        return []

    def to_payload(self, status="ok"):
        with self.lock:
            board_dict = {}
            for sq in chess.SQUARES:
                piece = self.display_board.piece_at(sq)
                if piece:
                    board_dict[chess.square_name(sq)] = piece.symbol()

            game_over = self.display_board.is_game_over()
            active_path = self.current_node.path_from_root()[1:]
            current_ply = self.current_node.ply

            main_end = self.current_node
            while main_end.children:
                main_end = main_end.children[0]

            tree_struct = self._serialize_tree()
            game_summaries = [
                {
                    "index": g["index"],
                    "title": g.get("title") or g["label"],
                    "label": g.get("title") or g["label"],
                    "event": g["event"],
                    "white": g["white"],
                    "black": g["black"],
                    "result": g["result"],
                    "has_fen": g["has_fen"],
                    "move_count": g["move_count"],
                    "flipped": g.get("flipped"),
                }
                for g in self.pgn_games
            ]

            return {
                "status": status,
                "version": self.version,
                "board": board_dict,
                "fen": self.display_board.fen(),
                "has_fen": bool(self.start_fen and self.start_fen != chess.STARTING_FEN),
                "turn": "w" if self.display_board.turn == chess.WHITE else "b",
                "in_check": self.display_board.is_check(),
                "game_over": game_over,
                "result": self.display_board.result() if game_over else "*",
                "node_id": self.current_node.id,
                "move_index": current_ply,
                "total_moves": main_end.ply,
                "san_history": self.get_active_line_history(),
                "move_tree": tree_struct["flat"],
                "tree_structured": tree_struct,
                "pgn_text": self._build_pgn_from_node_unlocked(self.root),
                "pgn_games": game_summaries,
                "current_game_index": self.current_game_index,
                "staged_collection_count": len(self.staged_collection_games),
                "free_edit_mode": self.free_edit_mode,
                "last_move": self.get_last_move_squares(),
                "last_reply_san": self.last_reply_san,
                "last_reply_spoken": self.last_reply_spoken,
                "at_branch_end": len(self.current_node.children) == 0,
                "has_more_branches": self._has_unexplored_sibling_branch_unlocked(),
                "legal_moves": [] if game_over else [m.uci() for m in self.display_board.legal_moves],
                "eval": dict(self.last_eval),
                "current_note": self.current_node.note if self.current_node is not self.root else "",
                "explanation": self.current_node.explanation if self.current_node is not self.root else "",
                "active_repertoire": dict(self.active_repertoire) if self.active_repertoire else None,
                "detected_side": self._detect_side_unlocked(active_path),
            }
