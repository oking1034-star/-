"""Family Night (ليلة العائلة) - Multi-Room Web & LAN Party Game Server.

Zero-dependency Python 3 standard library server supporting:
- Multiple concurrent rooms (ready for both public cloud hosting and local Wi-Fi)
- 2 to 10 players on mobile browsers + a main Host TV/laptop screen
- Individual (Free-for-All) and Two Teams modes
- 5 mini-games: Quick Trivia, Taboo (لا تقلها), Charades (تمثيل صامت),
  Closest Number (خمن الرقم), and Family Vote (مين في العائلة؟)
- Real-time Server-Sent Events (SSE) + state-version polling fallback
- Installable PWA support (/manifest.webmanifest, /sw.js)
"""

from __future__ import annotations

import json
import mimetypes
import os
import random
import secrets
import socket
import sys
import threading
import time
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from content import (
    CHARADES_CARDS,
    FAMILY_VOTE_PROMPTS,
    NUMBER_QUESTIONS,
    TABOO_CARDS,
    TRIVIA_QUESTIONS,
)
from qr import render_qr_svg

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

MIN_PLAYERS = 2
MAX_PLAYERS = 10
ROOM_IDLE_TTL_SECONDS = 6 * 3600

AVATARS = ["🦁", "🦊", "🐼", "🐨", "🐸", "🦉", "🐙", "🦄", "🐯", "🐝", "🌟", "🚀"]

GAME_TYPES = {
    "trivia": {
        "id": "trivia",
        "title": "سؤال وجواب سريع",
        "icon": "🧠",
        "description": "اختر الإجابة الصحيحة بأسرع وقت على جوالك!",
        "duration": 22,
    },
    "taboo": {
        "id": "taboo",
        "title": "لا تقلها!",
        "icon": "🙊",
        "description": "اشرح الكلمة السرية بدون نطق الكلمات الممنوعة!",
        "duration": 45,
    },
    "charades": {
        "id": "charades",
        "title": "تمثيل صامت",
        "icon": "🎭",
        "description": "مثّل الجملة بالحركات فقط بدون أي كلمة!",
        "duration": 45,
    },
    "number_guess": {
        "id": "number_guess",
        "title": "خمن الرقم الأقرب",
        "icon": "🔢",
        "description": "اكتب أقرب رقم للإجابة الحقيقية!",
        "duration": 25,
    },
    "family_vote": {
        "id": "family_vote",
        "title": "مين في العائلة؟",
        "icon": "🗳️",
        "description": "صوّت للشخص المناسب.. من يوافق الأغلبية يكسب!",
        "duration": 25,
    },
}


def get_lan_ip() -> str:
    """Detect the primary LAN IPv4 address for phones on the same Wi-Fi."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass
    return "127.0.0.1"


class GameEngine:
    """Thread-safe state machine for one Family Night room."""

    def __init__(self, port: int, room_code: str | None = None) -> None:
        self.lock = threading.RLock()
        self.cond = threading.Condition(self.lock)
        self.port = port
        self.version = 1
        self.room_code = room_code or str(random.randint(1000, 9999))
        self.host_token = secrets.token_urlsafe(16)
        self.last_activity = time.time()

        # Lobby settings
        self.mode = "individual"  # "individual" | "teams"
        self.team_names = {
            "A": "الفريق الأزرق 🌊",
            "B": "الفريق الذهبي 🌟",
        }
        self.total_rounds = 6
        self.enabled_games = ["trivia", "taboo", "charades", "number_guess", "family_vote"]

        # Players: list of dicts preserving join order
        self.players: list[dict[str, Any]] = []
        self.team_scores = {"A": 0, "B": 0}

        # Match runtime state
        self.phase = "lobby"  # lobby | round_intro | playing | round_result | game_over
        self.current_round = 0
        self.round_schedule: list[str] = []
        self.current_game: str | None = None
        self.phase_started_at = 0.0
        self.phase_ends_at = 0.0

        # Content decks (shuffled copies so nothing repeats in a match)
        self._decks: dict[str, list[Any]] = {}
        self._turn_cursor = 0
        self._team_turn_cursor = "A"

        # Current round payload
        self.round_data: dict[str, Any] = {}
        self.last_result: dict[str, Any] = {}

    def _bump(self) -> None:
        self.version += 1
        self.last_activity = time.time()
        self.cond.notify_all()

    def _refill_deck(self, kind: str) -> list[Any]:
        source_map = {
            "trivia": TRIVIA_QUESTIONS,
            "taboo": TABOO_CARDS,
            "charades": CHARADES_CARDS,
            "number_guess": NUMBER_QUESTIONS,
            "family_vote": FAMILY_VOTE_PROMPTS,
        }
        items = list(source_map[kind])
        random.shuffle(items)
        self._decks[kind] = items
        return items

    def _draw_card(self, kind: str) -> Any:
        deck = self._decks.get(kind)
        if not deck:
            deck = self._refill_deck(kind)
        return deck.pop()

    def _find_player(self, player_id: str | None = None, token: str | None = None) -> dict[str, Any] | None:
        for p in self.players:
            if player_id and p["id"] == player_id:
                return p
            if token and p["token"] == token:
                return p
        return None

    def _team_members(self, team: str) -> list[dict[str, Any]]:
        return [p for p in self.players if p["team"] == team]

    def _choose_balanced_team(self) -> str:
        count_a = len(self._team_members("A"))
        count_b = len(self._team_members("B"))
        return "A" if count_a <= count_b else "B"

    # ---------------- Lobby & Connection Actions ----------------

    def join_player(
        self,
        room_code: str,
        name: str,
        avatar: str | None = None,
        team: str | None = None,
        token: str | None = None,
    ) -> dict[str, Any]:
        with self.lock:
            clean_code = (room_code or "").strip()
            if clean_code != self.room_code:
                raise ValueError("رمز الغرفة غير صحيح! تأكد من الرقم الظاهر على الشاشة الرئيسية.")

            if token:
                existing = self._find_player(token=token)
                if existing:
                    existing["last_seen"] = time.time()
                    if name and name.strip():
                        clean_name = name.strip()[:20]
                        if not any(p["id"] != existing["id"] and p["name"] == clean_name for p in self.players):
                            existing["name"] = clean_name
                    if avatar and avatar in AVATARS:
                        existing["avatar"] = avatar
                    self._bump()
                    return {
                        "room_code": self.room_code,
                        "player_id": existing["id"],
                        "token": existing["token"],
                    }

            if self.phase != "lobby":
                raise ValueError("اللعبة بدأت بالفعل! انتظر الجولة القادمة أو اطلب من المضيف إعادة اللعبة.")

            if len(self.players) >= MAX_PLAYERS:
                raise ValueError(f"الغرفة ممتلئة! الحد الأقصى هو {MAX_PLAYERS} لاعبين.")

            clean_name = (name or "").strip()[:20]
            if len(clean_name) < 2:
                raise ValueError("يرجى كتابة اسم من حرفين على الأقل.")

            if any(p["name"].lower() == clean_name.lower() for p in self.players):
                raise ValueError("هذا الاسم مستخدم بالفعل! اختر اسماً آخر.")

            chosen_avatar = avatar if avatar in AVATARS else AVATARS[len(self.players) % len(AVATARS)]
            chosen_team = team if team in ("A", "B") else self._choose_balanced_team()

            player = {
                "id": f"p_{secrets.token_hex(4)}",
                "token": secrets.token_urlsafe(16),
                "name": clean_name,
                "avatar": chosen_avatar,
                "team": chosen_team,
                "score": 0,
                "round_delta": 0,
                "stats": {"trivia_correct": 0, "cards_won": 0, "votes_received": 0},
                "last_seen": time.time(),
            }
            self.players.append(player)
            self._bump()
            return {"room_code": self.room_code, "player_id": player["id"], "token": player["token"]}

    def leave_player(self, token: str) -> None:
        with self.lock:
            p = self._find_player(token=token)
            if not p:
                return
            self.players = [x for x in self.players if x["id"] != p["id"]]
            self._bump()

    def kick_player(self, host_token: str, player_id: str) -> None:
        with self.lock:
            self._require_host(host_token)
            self.players = [p for p in self.players if p["id"] != player_id]
            if len(self.players) < MIN_PLAYERS and self.phase not in ("lobby", "game_over"):
                self.phase = "lobby"
                self.current_round = 0
                self.round_data = {}
            self._bump()

    def switch_player_team(self, player_token: str, team: str) -> None:
        with self.lock:
            p = self._find_player(token=player_token)
            if not p:
                raise ValueError("اللاعب غير موجود.")
            if self.phase != "lobby":
                raise ValueError("لا يمكن تغيير الفريق بعد بدء اللعبة.")
            if team not in ("A", "B"):
                raise ValueError("فريق غير صالح.")
            p["team"] = team
            self._bump()

    def _require_host(self, host_token: str) -> None:
        if host_token != self.host_token:
            raise PermissionError("هذه الصلاحية للمضيف (الشاشة الرئيسية) فقط.")

    def claim_host(self, existing_token: str | None = None) -> str:
        with self.lock:
            return self.host_token

    def update_settings(self, host_token: str, payload: dict[str, Any]) -> None:
        with self.lock:
            self._require_host(host_token)
            if self.phase != "lobby":
                raise ValueError("لا يمكن تعديل الإعدادات أثناء اللعب.")

            if "mode" in payload and payload["mode"] in ("individual", "teams"):
                self.mode = payload["mode"]

            if "team_names" in payload and isinstance(payload["team_names"], dict):
                for key in ("A", "B"):
                    val = str(payload["team_names"].get(key, "")).strip()[:24]
                    if val:
                        self.team_names[key] = val

            if "total_rounds" in payload:
                try:
                    r = int(payload["total_rounds"])
                    self.total_rounds = max(2, min(12, r))
                except (TypeError, ValueError):
                    pass

            if "enabled_games" in payload and isinstance(payload["enabled_games"], list):
                valid = [g for g in payload["enabled_games"] if g in GAME_TYPES]
                if valid:
                    self.enabled_games = valid

            if payload.get("auto_balance_teams"):
                shuffled = self.players[:]
                random.shuffle(shuffled)
                for idx, p in enumerate(shuffled):
                    p["team"] = "A" if idx % 2 == 0 else "B"

            if "assign_team" in payload and isinstance(payload["assign_team"], dict):
                pid = payload["assign_team"].get("player_id")
                t = payload["assign_team"].get("team")
                p = self._find_player(player_id=pid)
                if p and t in ("A", "B"):
                    p["team"] = t

            self._bump()

    # ---------------- Match Lifecycle ----------------

    def start_game(self, host_token: str) -> None:
        with self.lock:
            self._require_host(host_token)
            if len(self.players) < MIN_PLAYERS:
                raise ValueError(f"تحتاج على الأقل إلى {MIN_PLAYERS} لاعبين لبدء اللعبة.")
            if len(self.players) > MAX_PLAYERS:
                raise ValueError(f"الحد الأقصى هو {MAX_PLAYERS} لاعبين.")
            if self.mode == "teams":
                if not self._team_members("A") or not self._team_members("B"):
                    raise ValueError("في وضع الفريقين، يجب أن يكون هناك لاعب واحد على الأقل في كل فريق!")

            for p in self.players:
                p["score"] = 0
                p["round_delta"] = 0
                p["stats"] = {"trivia_correct": 0, "cards_won": 0, "votes_received": 0}
            self.team_scores = {"A": 0, "B": 0}
            self._decks.clear()
            self._turn_cursor = 0
            self._team_turn_cursor = "A"

            games = self.enabled_games[:] or list(GAME_TYPES.keys())
            schedule: list[str] = []
            while len(schedule) < self.total_rounds:
                chunk = games[:]
                random.shuffle(chunk)
                if schedule and len(chunk) > 1 and chunk[0] == schedule[-1]:
                    chunk[0], chunk[1] = chunk[1], chunk[0]
                schedule.extend(chunk)
            self.round_schedule = schedule[: self.total_rounds]
            self.current_round = 0
            self.last_result = {}
            self._begin_next_round()

    def reset_to_lobby(self, host_token: str, keep_players: bool = True) -> None:
        with self.lock:
            self._require_host(host_token)
            self.phase = "lobby"
            self.current_round = 0
            self.current_game = None
            self.round_data = {}
            self.last_result = {}
            self.team_scores = {"A": 0, "B": 0}
            if keep_players:
                for p in self.players:
                    p["score"] = 0
                    p["round_delta"] = 0
                    p["stats"] = {"trivia_correct": 0, "cards_won": 0, "votes_received": 0}
            else:
                self.players = []
            self._bump()

    def _begin_next_round(self) -> None:
        if self.current_round >= self.total_rounds:
            self.phase = "game_over"
            self.phase_started_at = time.time()
            self.phase_ends_at = 0.0
            self._bump()
            return

        self.current_round += 1
        self.current_game = self.round_schedule[self.current_round - 1]
        for p in self.players:
            p["round_delta"] = 0

        self.phase = "round_intro"
        now = time.time()
        self.phase_started_at = now
        self.phase_ends_at = now + 4.5
        self.round_data = {"subturn_index": 0, "subturns_total": 1}
        self._bump()

    def advance_phase(self, host_token: str) -> None:
        with self.lock:
            self._require_host(host_token)
            if self.phase == "round_intro":
                self._start_playing_phase()
            elif self.phase == "playing":
                self._finish_playing_turn_or_round()
            elif self.phase == "round_result":
                self._begin_next_round()

    def _pick_next_actor(self, team: str | None = None) -> dict[str, Any]:
        if team in ("A", "B"):
            members = self._team_members(team)
            idx = self.round_data.get(f"cursor_{team}", 0)
            actor = members[idx % len(members)]
            self.round_data[f"cursor_{team}"] = idx + 1
            return actor
        actor = self.players[self._turn_cursor % len(self.players)]
        self._turn_cursor += 1
        return actor

    def _start_playing_phase(self) -> None:
        assert self.current_game is not None
        gtype = self.current_game
        now = time.time()
        self.phase = "playing"
        self.phase_started_at = now

        if gtype == "trivia":
            q = self._draw_card("trivia")
            self.round_data = {
                "question": q["question"],
                "category": q["category"],
                "options": q["options"],
                "answer": q["answer"],
                "submissions": {},
            }
            self.phase_ends_at = now + GAME_TYPES["trivia"]["duration"]

        elif gtype == "number_guess":
            q = self._draw_card("number_guess")
            self.round_data = {
                "question": q["question"],
                "answer": q["answer"],
                "unit": q["unit"],
                "submissions": {},
            }
            self.phase_ends_at = now + GAME_TYPES["number_guess"]["duration"]

        elif gtype == "family_vote":
            prompt = self._draw_card("family_vote")
            self.round_data = {
                "prompt": prompt,
                "submissions": {},
            }
            self.phase_ends_at = now + GAME_TYPES["family_vote"]["duration"]

        elif gtype in ("taboo", "charades"):
            subturns = 2 if self.mode == "teams" else (2 if len(self.players) <= 4 else 1)
            self.round_data = {
                "subturn_index": 0,
                "subturns_total": subturns,
                "turn_logs": [],
                "team_round_points": {"A": 0, "B": 0},
            }
            self._setup_actor_subturn(gtype)

        self._bump()

    def _setup_actor_subturn(self, gtype: str) -> None:
        now = time.time()
        sub_idx = self.round_data["subturn_index"]
        if self.mode == "teams":
            team = "A" if sub_idx % 2 == 0 else "B"
            actor = self._pick_next_actor(team=team)
        else:
            team = None
            actor = self._pick_next_actor()

        card = self._draw_card(gtype)
        self.phase_started_at = now
        self.phase_ends_at = now + GAME_TYPES[gtype]["duration"]
        self.round_data.update(
            {
                "active_player_id": actor["id"],
                "active_team": team,
                "secret_card": card,
                "skips_left": 3,
                "turn_cards_won": 0,
                "turn_fouls": 0,
            }
        )

    # ---------------- Player Gameplay Actions ----------------

    def submit_answer(self, token: str, payload: dict[str, Any]) -> None:
        with self.lock:
            p = self._find_player(token=token)
            if not p:
                raise ValueError("جلسة اللاعب غير صالحة.")
            if self.phase != "playing":
                raise ValueError("انتهى وقت الإجابة.")

            gtype = self.current_game
            if gtype == "trivia":
                if p["id"] in self.round_data["submissions"]:
                    return
                opt = int(payload.get("option", -1))
                if not (0 <= opt < len(self.round_data["options"])):
                    raise ValueError("خيار غير صالح.")
                elapsed = max(0.0, time.time() - self.phase_started_at)
                self.round_data["submissions"][p["id"]] = {"option": opt, "elapsed": elapsed}
                if len(self.round_data["submissions"]) >= len(self.players):
                    self._finish_playing_turn_or_round()
                    return

            elif gtype == "number_guess":
                if p["id"] in self.round_data["submissions"]:
                    return
                raw_val = payload.get("value")
                try:
                    val = float(str(raw_val).strip())
                except (TypeError, ValueError):
                    raise ValueError("يرجى إدخال رقم صحيح.")
                self.round_data["submissions"][p["id"]] = val
                if len(self.round_data["submissions"]) >= len(self.players):
                    self._finish_playing_turn_or_round()
                    return

            elif gtype == "family_vote":
                if p["id"] in self.round_data["submissions"]:
                    return
                target_id = str(payload.get("target_id", ""))
                if not self._find_player(player_id=target_id):
                    raise ValueError("اللاعب المختار غير موجود.")
                self.round_data["submissions"][p["id"]] = target_id
                if len(self.round_data["submissions"]) >= len(self.players):
                    self._finish_playing_turn_or_round()
                    return

            else:
                raise ValueError("هذا التحدي لا يقبل إجابات مكتوبة.")

            self._bump()

    def actor_action(self, token: str | None, host_token: str | None, action: str, guesser_id: str | None = None) -> None:
        with self.lock:
            if self.phase != "playing" or self.current_game not in ("taboo", "charades"):
                raise ValueError("لا يوجد دور تمثيل أو وصف نشط حالياً.")

            is_host = host_token == self.host_token
            player = self._find_player(token=token) if token else None
            active_id = self.round_data.get("active_player_id")
            is_actor = player is not None and player["id"] == active_id

            if not (is_actor or is_host):
                raise PermissionError("فقط اللاعب صاحب الدور أو المضيف يمكنه تسجيل النتيجة.")

            actor = self._find_player(player_id=active_id)
            if not actor:
                return

            gtype = self.current_game
            card = self.round_data["secret_card"]
            card_label = card["word"] if gtype == "taboo" else card["prompt"]

            if action == "correct":
                if self.mode == "teams":
                    team = actor["team"]
                    self.team_scores[team] += 100
                    self.round_data["team_round_points"][team] += 100
                    actor["score"] += 80
                    actor["round_delta"] += 80
                    actor["stats"]["cards_won"] += 1
                    self.round_data["turn_cards_won"] += 1
                    self.round_data["turn_logs"].append(
                        {
                            "card": card_label,
                            "status": "correct",
                            "actor": actor["name"],
                            "team": team,
                            "guesser": self.team_names[team],
                        }
                    )
                else:
                    guesser = self._find_player(player_id=guesser_id)
                    if not guesser or guesser["id"] == actor["id"]:
                        raise ValueError("اختر اللاعب الذي خمّن الإجابة الصحيحة.")
                    actor["score"] += 80
                    actor["round_delta"] += 80
                    actor["stats"]["cards_won"] += 1
                    guesser["score"] += 100
                    guesser["round_delta"] += 100
                    guesser["stats"]["cards_won"] += 1
                    self.round_data["turn_cards_won"] += 1
                    self.round_data["turn_logs"].append(
                        {
                            "card": card_label,
                            "status": "correct",
                            "actor": actor["name"],
                            "guesser": guesser["name"],
                        }
                    )
                self.round_data["secret_card"] = self._draw_card(gtype)

            elif action == "skip":
                if self.round_data["skips_left"] <= 0:
                    raise ValueError("انتهت مرات التخطي المتاحة في هذا الدور!")
                self.round_data["skips_left"] -= 1
                self.round_data["turn_logs"].append(
                    {"card": card_label, "status": "skip", "actor": actor["name"]}
                )
                self.round_data["secret_card"] = self._draw_card(gtype)

            elif action == "foul":
                if self.mode == "teams":
                    team = actor["team"]
                    self.team_scores[team] = max(0, self.team_scores[team] - 30)
                    self.round_data["team_round_points"][team] -= 30
                else:
                    actor["score"] = max(0, actor["score"] - 30)
                    actor["round_delta"] -= 30
                self.round_data["turn_fouls"] += 1
                self.round_data["turn_logs"].append(
                    {"card": card_label, "status": "foul", "actor": actor["name"]}
                )
                self.round_data["secret_card"] = self._draw_card(gtype)

            elif action == "end_turn":
                self._finish_playing_turn_or_round()
                return

            else:
                raise ValueError("إجراء غير معروف.")

            self._bump()

    # ---------------- Scoring & Round Resolution ----------------

    def _award_team_average_from_players(self, player_points: dict[str, int]) -> dict[str, int]:
        gained = {"A": 0, "B": 0}
        if self.mode != "teams":
            return gained
        for team in ("A", "B"):
            members = self._team_members(team)
            if not members:
                continue
            avg = round(sum(player_points.get(m["id"], 0) for m in members) / len(members))
            self.team_scores[team] += avg
            gained[team] = avg
        return gained

    def _finish_playing_turn_or_round(self) -> None:
        gtype = self.current_game
        if gtype in ("taboo", "charades"):
            sub_idx = self.round_data.get("subturn_index", 0)
            total_sub = self.round_data.get("subturns_total", 1)
            if sub_idx + 1 < total_sub:
                self.round_data["subturn_index"] = sub_idx + 1
                self._setup_actor_subturn(gtype)
                self._bump()
                return

        player_points: dict[str, int] = {p["id"]: 0 for p in self.players}

        if gtype == "trivia":
            correct_idx = self.round_data["answer"]
            dur = GAME_TYPES["trivia"]["duration"]
            subs = self.round_data["submissions"]
            details = []
            for p in self.players:
                sub = subs.get(p["id"])
                if sub and sub["option"] == correct_idx:
                    speed_bonus = max(0, round(50 * (1.0 - min(sub["elapsed"], dur) / dur)))
                    pts = 100 + speed_bonus
                    p["score"] += pts
                    p["round_delta"] += pts
                    p["stats"]["trivia_correct"] += 1
                    player_points[p["id"]] = pts
                    details.append({"id": p["id"], "name": p["name"], "avatar": p["avatar"], "correct": True, "pts": pts})
                else:
                    chosen = sub["option"] if sub else None
                    details.append({"id": p["id"], "name": p["name"], "avatar": p["avatar"], "correct": False, "pts": 0, "chosen": chosen})
            team_gained = self._award_team_average_from_players(player_points)
            self.last_result = {
                "type": "trivia",
                "question": self.round_data["question"],
                "correct_option": self.round_data["options"][correct_idx],
                "correct_index": correct_idx,
                "details": details,
                "team_gained": team_gained,
            }

        elif gtype == "number_guess":
            target = self.round_data["answer"]
            subs = self.round_data["submissions"]
            ranked = []
            for p in self.players:
                if p["id"] in subs:
                    guess = subs[p["id"]]
                    diff = abs(guess - target)
                    ranked.append((diff, p, guess))
            ranked.sort(key=lambda x: x[0])
            details = []
            if ranked:
                best_diff = ranked[0][0]
                for rank_i, (diff, p, guess) in enumerate(ranked):
                    if diff == best_diff:
                        pts = 150
                    elif rank_i == 1:
                        pts = 90
                    elif rank_i == 2:
                        pts = 50
                    else:
                        pts = 20
                    p["score"] += pts
                    p["round_delta"] += pts
                    player_points[p["id"]] = pts
                    details.append(
                        {
                            "id": p["id"],
                            "name": p["name"],
                            "avatar": p["avatar"],
                            "guess": int(guess) if float(guess).is_integer() else round(guess, 2),
                            "diff": int(diff) if float(diff).is_integer() else round(diff, 2),
                            "pts": pts,
                            "winner": diff == best_diff,
                        }
                    )
            team_gained = self._award_team_average_from_players(player_points)
            self.last_result = {
                "type": "number_guess",
                "question": self.round_data["question"],
                "answer": target,
                "unit": self.round_data["unit"],
                "details": details,
                "team_gained": team_gained,
            }

        elif gtype == "family_vote":
            subs = self.round_data["submissions"]
            tally: dict[str, int] = {p["id"]: 0 for p in self.players}
            for target_id in subs.values():
                if target_id in tally:
                    tally[target_id] += 1

            max_votes = max(tally.values()) if tally else 0
            majority_ids = [pid for pid, cnt in tally.items() if cnt == max_votes and max_votes > 0]

            for pid in majority_ids:
                target_p = self._find_player(player_id=pid)
                if target_p:
                    target_p["stats"]["votes_received"] += max_votes

            for voter_id, target_id in subs.items():
                if target_id in majority_ids:
                    voter = self._find_player(player_id=voter_id)
                    if voter:
                        voter["score"] += 100
                        voter["round_delta"] += 100
                        player_points[voter_id] = 100

            team_gained = self._award_team_average_from_players(player_points)
            vote_bars = []
            for p in self.players:
                vote_bars.append(
                    {
                        "id": p["id"],
                        "name": p["name"],
                        "avatar": p["avatar"],
                        "votes": tally[p["id"]],
                        "is_winner": p["id"] in majority_ids,
                    }
                )
            vote_bars.sort(key=lambda x: x["votes"], reverse=True)
            self.last_result = {
                "type": "family_vote",
                "prompt": self.round_data["prompt"],
                "vote_bars": vote_bars,
                "majority_names": [
                    self._find_player(player_id=pid)["name"]
                    for pid in majority_ids
                    if self._find_player(player_id=pid)
                ],
                "team_gained": team_gained,
            }

        elif gtype in ("taboo", "charades"):
            self.last_result = {
                "type": gtype,
                "logs": self.round_data.get("turn_logs", []),
                "team_gained": self.round_data.get("team_round_points", {"A": 0, "B": 0}),
            }

        self.phase = "round_result"
        self.phase_started_at = time.time()
        self.phase_ends_at = 0.0
        self._bump()

    def tick(self) -> None:
        with self.lock:
            if self.phase in ("round_intro", "playing") and self.phase_ends_at > 0:
                if time.time() >= self.phase_ends_at:
                    if self.phase == "round_intro":
                        self._start_playing_phase()
                    elif self.phase == "playing":
                        self._finish_playing_turn_or_round()

    # ---------------- State Serialization (Secret-Safe) ----------------

    def _public_players(self) -> list[dict[str, Any]]:
        return [
            {
                "id": p["id"],
                "name": p["name"],
                "avatar": p["avatar"],
                "team": p["team"],
                "score": p["score"],
                "round_delta": p["round_delta"],
                "stats": p["stats"],
            }
            for p in self.players
        ]

    def get_state_for_host(self, join_base_url: str | None = None) -> dict[str, Any]:
        with self.lock:
            base = join_base_url or f"http://{get_lan_ip()}:{self.port}"
            join_url = f"{base.rstrip('/')}/play?room={self.room_code}"
            state = self._base_state()
            state["role"] = "host"
            state["room_code"] = self.room_code
            state["join_url"] = join_url

            if self.phase == "playing":
                gtype = self.current_game
                if gtype == "trivia":
                    state["round"] = {
                        "category": self.round_data["category"],
                        "question": self.round_data["question"],
                        "options": self.round_data["options"],
                        "answered_ids": list(self.round_data["submissions"].keys()),
                    }
                elif gtype == "number_guess":
                    state["round"] = {
                        "question": self.round_data["question"],
                        "answered_ids": list(self.round_data["submissions"].keys()),
                    }
                elif gtype == "family_vote":
                    state["round"] = {
                        "prompt": self.round_data["prompt"],
                        "answered_ids": list(self.round_data["submissions"].keys()),
                    }
                elif gtype in ("taboo", "charades"):
                    active = self._find_player(player_id=self.round_data.get("active_player_id"))
                    state["round"] = {
                        "active_player": {
                            "id": active["id"],
                            "name": active["name"],
                            "avatar": active["avatar"],
                            "team": active["team"],
                        }
                        if active
                        else None,
                        "active_team": self.round_data.get("active_team"),
                        "subturn_index": self.round_data.get("subturn_index", 0),
                        "subturns_total": self.round_data.get("subturns_total", 1),
                        "turn_cards_won": self.round_data.get("turn_cards_won", 0),
                        "turn_fouls": self.round_data.get("turn_fouls", 0),
                        "skips_left": self.round_data.get("skips_left", 0),
                        "recent_logs": self.round_data.get("turn_logs", [])[-5:],
                    }
            return state

    def get_state_for_player(self, token: str | None) -> dict[str, Any]:
        with self.lock:
            me = self._find_player(token=token) if token else None
            state = self._base_state()
            state["role"] = "player"
            state["room_code"] = self.room_code
            state["me"] = (
                {
                    "id": me["id"],
                    "name": me["name"],
                    "avatar": me["avatar"],
                    "team": me["team"],
                    "score": me["score"],
                    "round_delta": me["round_delta"],
                }
                if me
                else None
            )

            if self.phase == "playing" and me:
                gtype = self.current_game
                if gtype == "trivia":
                    sub = self.round_data["submissions"].get(me["id"])
                    state["round"] = {
                        "category": self.round_data["category"],
                        "question": self.round_data["question"],
                        "options": self.round_data["options"],
                        "my_choice": sub["option"] if sub else None,
                    }
                elif gtype == "number_guess":
                    state["round"] = {
                        "question": self.round_data["question"],
                        "my_guess": self.round_data["submissions"].get(me["id"]),
                    }
                elif gtype == "family_vote":
                    state["round"] = {
                        "prompt": self.round_data["prompt"],
                        "my_vote": self.round_data["submissions"].get(me["id"]),
                    }
                elif gtype in ("taboo", "charades"):
                    active_id = self.round_data.get("active_player_id")
                    active = self._find_player(player_id=active_id)
                    is_actor = me["id"] == active_id
                    r_info: dict[str, Any] = {
                        "is_actor": is_actor,
                        "active_player_name": active["name"] if active else "",
                        "active_player_avatar": active["avatar"] if active else "",
                        "active_team": self.round_data.get("active_team"),
                        "turn_cards_won": self.round_data.get("turn_cards_won", 0),
                        "skips_left": self.round_data.get("skips_left", 0),
                    }
                    if is_actor:
                        r_info["secret_card"] = self.round_data["secret_card"]
                    state["round"] = r_info
            return state

    def _base_state(self) -> dict[str, Any]:
        now = time.time()
        remaining = max(0.0, self.phase_ends_at - now) if self.phase_ends_at > 0 else 0.0
        leaderboard = sorted(self._public_players(), key=lambda x: x["score"], reverse=True)
        return {
            "version": self.version,
            "server_time": now,
            "remaining_seconds": round(remaining, 1),
            "phase": self.phase,
            "mode": self.mode,
            "team_names": self.team_names,
            "team_scores": self.team_scores,
            "total_rounds": self.total_rounds,
            "current_round": self.current_round,
            "current_game": GAME_TYPES[self.current_game] if self.current_game else None,
            "enabled_games": self.enabled_games,
            "available_games": list(GAME_TYPES.values()),
            "players": self._public_players(),
            "leaderboard": leaderboard,
            "min_players": MIN_PLAYERS,
            "max_players": MAX_PLAYERS,
            "avatars": AVATARS,
            "last_result": self.last_result if self.phase in ("round_result", "game_over") else None,
        }


class RoomManager:
    """Thread-safe registry managing multiple concurrent GameEngine rooms."""

    def __init__(self, port: int) -> None:
        self.port = port
        self.lock = threading.RLock()
        self.rooms: dict[str, GameEngine] = {}

    def _generate_code(self) -> str:
        for _ in range(500):
            code = str(random.randint(1000, 9999))
            if code not in self.rooms:
                return code
        return str(random.randint(10000, 99999))

    def create_room(self) -> GameEngine:
        with self.lock:
            code = self._generate_code()
            eng = GameEngine(port=self.port, room_code=code)
            self.rooms[code] = eng
            return eng

    def claim_or_create_room(self, room_code: str | None = None, host_token: str | None = None) -> GameEngine:
        with self.lock:
            clean = (room_code or "").strip()
            if clean and clean in self.rooms:
                eng = self.rooms[clean]
                if host_token and host_token == eng.host_token:
                    return eng
            return self.create_room()

    def get_room(self, room_code: str | None) -> GameEngine | None:
        with self.lock:
            clean = (room_code or "").strip()
            if clean and clean in self.rooms:
                return self.rooms[clean]
            return None

    def require_room(self, room_code: str | None) -> GameEngine:
        eng = self.get_room(room_code)
        if not eng:
            raise ValueError("رمز الغرفة غير موجود! تأكد من الرقم الظاهر على الشاشة الرئيسية.")
        return eng

    def tick_all(self) -> None:
        with self.lock:
            engines = list(self.rooms.values())
            now = time.time()
            stale = [
                code
                for code, e in self.rooms.items()
                if now - e.last_activity > ROOM_IDLE_TTL_SECONDS
            ]
            for code in stale:
                del self.rooms[code]
        for eng in engines:
            eng.tick()


def make_handler(manager: RoomManager):
    class GameRequestHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            return

        def _public_base_url(self) -> str:
            proto = self.headers.get("X-Forwarded-Proto", "http").split(",")[0].strip() or "http"
            host_hdr = self.headers.get("Host", "").strip()
            if not host_hdr or host_hdr.startswith("localhost") or host_hdr.startswith("127.0.0.1"):
                return f"http://{get_lan_ip()}:{manager.port}"
            return f"{proto}://{host_hdr}"

        def _send_json(self, status: int, data: dict[str, Any]) -> None:
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _send_file(self, file_path: Path, extra_headers: dict[str, str] | None = None) -> None:
            if not file_path.exists() or not file_path.is_file():
                self.send_error(HTTPStatus.NOT_FOUND, "Not Found")
                return
            mime, _ = mimetypes.guess_type(str(file_path))
            if file_path.suffix == ".js":
                mime = "application/javascript; charset=utf-8"
            elif file_path.suffix == ".css":
                mime = "text/css; charset=utf-8"
            elif file_path.suffix == ".html":
                mime = "text/html; charset=utf-8"
            elif file_path.suffix == ".webmanifest":
                mime = "application/manifest+json; charset=utf-8"
            elif file_path.suffix == ".svg":
                mime = "image/svg+xml; charset=utf-8"
            data = file_path.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", mime or "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0 or length > 65536:
                return {}
            raw = self.rfile.read(length)
            try:
                return json.loads(raw.decode("utf-8"))
            except json.JSONDecodeError:
                return {}

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            if path == "/" or path == "/index.html":
                self._send_file(STATIC_DIR / "index.html")
                return
            if path == "/host":
                self._send_file(STATIC_DIR / "host.html")
                return
            if path == "/play":
                self._send_file(STATIC_DIR / "play.html")
                return
            if path == "/sw.js":
                self._send_file(STATIC_DIR / "sw.js", {"Service-Worker-Allowed": "/"})
                return
            if path == "/manifest.webmanifest":
                self._send_file(STATIC_DIR / "manifest.webmanifest")
                return
            if path == "/health":
                self._send_json(HTTPStatus.OK, {"ok": True})
                return
            if path.startswith("/static/"):
                rel = path[len("/static/") :]
                safe_target = (STATIC_DIR / rel).resolve()
                if STATIC_DIR.resolve() not in safe_target.parents and safe_target != STATIC_DIR.resolve():
                    self.send_error(HTTPStatus.FORBIDDEN)
                    return
                self._send_file(safe_target)
                return

            if path == "/api/qr.svg":
                room_code = qs.get("room", [""])[0]
                text = qs.get("text", [""])[0]
                if not text:
                    base = self._public_base_url()
                    text = f"{base}/play?room={room_code}" if room_code else f"{base}/play"
                svg = render_qr_svg(text)
                raw = svg.encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/svg+xml; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(raw)
                return

            if path == "/api/state":
                role = qs.get("role", ["player"])[0]
                token = qs.get("token", [None])[0]
                room_code = qs.get("room", [None])[0]
                eng = manager.get_room(room_code)
                if not eng:
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "version": 0,
                            "room_found": False,
                            "phase": "lobby",
                            "me": None,
                            "avatars": AVATARS,
                        },
                    )
                    return
                if role == "host":
                    st = eng.get_state_for_host(join_base_url=self._public_base_url())
                else:
                    st = eng.get_state_for_player(token)
                st["room_found"] = True
                self._send_json(HTTPStatus.OK, st)
                return

            if path == "/api/events":
                role = qs.get("role", ["player"])[0]
                token = qs.get("token", [None])[0]
                room_code = qs.get("room", [None])[0]
                eng = manager.get_room(room_code)
                if not eng:
                    self.send_error(HTTPStatus.NOT_FOUND, "Room not found")
                    return
                base_url = self._public_base_url()

                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.send_header("X-Accel-Buffering", "no")
                self.end_headers()

                last_sent_ver = -1
                try:
                    while True:
                        with eng.cond:
                            if eng.version == last_sent_ver:
                                eng.cond.wait(timeout=15.0)
                            ver = eng.version
                        if ver != last_sent_ver:
                            payload = (
                                eng.get_state_for_host(join_base_url=base_url)
                                if role == "host"
                                else eng.get_state_for_player(token)
                            )
                            payload["room_found"] = True
                            msg = f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")
                            self.wfile.write(msg)
                            self.wfile.flush()
                            last_sent_ver = ver
                        else:
                            self.wfile.write(b": ping\n\n")
                            self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    return
                return

            self.send_error(HTTPStatus.NOT_FOUND, "Unknown endpoint")

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            body = self._read_json_body()

            try:
                if path == "/api/host/claim":
                    eng = manager.claim_or_create_room(
                        room_code=body.get("room_code"),
                        host_token=body.get("host_token"),
                    )
                    self._send_json(
                        HTTPStatus.OK,
                        {"ok": True, "room_code": eng.room_code, "host_token": eng.host_token},
                    )
                    return

                if path == "/api/host/new_room":
                    eng = manager.create_room()
                    self._send_json(
                        HTTPStatus.OK,
                        {"ok": True, "room_code": eng.room_code, "host_token": eng.host_token},
                    )
                    return

                room_code = str(body.get("room_code", "")).strip()
                eng = manager.require_room(room_code)

                if path == "/api/host/settings":
                    eng.update_settings(str(body.get("host_token", "")), body)
                    self._send_json(HTTPStatus.OK, {"ok": True})
                    return

                if path == "/api/host/start":
                    eng.start_game(str(body.get("host_token", "")))
                    self._send_json(HTTPStatus.OK, {"ok": True})
                    return

                if path == "/api/host/next":
                    eng.advance_phase(str(body.get("host_token", "")))
                    self._send_json(HTTPStatus.OK, {"ok": True})
                    return

                if path == "/api/host/reset":
                    if body.get("keep_players", True) is False:
                        eng._require_host(str(body.get("host_token", "")))
                        new_eng = manager.create_room()
                        self._send_json(
                            HTTPStatus.OK,
                            {
                                "ok": True,
                                "room_code": new_eng.room_code,
                                "host_token": new_eng.host_token,
                            },
                        )
                        return
                    eng.reset_to_lobby(str(body.get("host_token", "")), keep_players=True)
                    self._send_json(HTTPStatus.OK, {"ok": True, "room_code": eng.room_code})
                    return

                if path == "/api/host/kick":
                    eng.kick_player(str(body.get("host_token", "")), str(body.get("player_id", "")))
                    self._send_json(HTTPStatus.OK, {"ok": True})
                    return

                if path == "/api/join":
                    res = eng.join_player(
                        room_code=room_code,
                        name=str(body.get("name", "")),
                        avatar=body.get("avatar"),
                        team=body.get("team"),
                        token=body.get("token"),
                    )
                    self._send_json(HTTPStatus.OK, {"ok": True, **res})
                    return

                if path == "/api/leave":
                    eng.leave_player(str(body.get("token", "")))
                    self._send_json(HTTPStatus.OK, {"ok": True})
                    return

                if path == "/api/player/team":
                    eng.switch_player_team(str(body.get("token", "")), str(body.get("team", "")))
                    self._send_json(HTTPStatus.OK, {"ok": True})
                    return

                if path == "/api/player/submit":
                    eng.submit_answer(str(body.get("token", "")), body)
                    self._send_json(HTTPStatus.OK, {"ok": True})
                    return

                if path == "/api/actor/action":
                    eng.actor_action(
                        token=body.get("token"),
                        host_token=body.get("host_token"),
                        action=str(body.get("action", "")),
                        guesser_id=body.get("guesser_id"),
                    )
                    self._send_json(HTTPStatus.OK, {"ok": True})
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "مسار غير موجود"})

            except PermissionError as exc:
                self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": str(exc)})
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": f"خطأ داخلي: {exc}"})

    return GameRequestHandler


def run_server(port: int = 8080) -> None:
    manager = RoomManager(port=port)
    stop_event = threading.Event()

    def ticker() -> None:
        while not stop_event.is_set():
            manager.tick_all()
            stop_event.wait(0.5)

    t = threading.Thread(target=ticker, daemon=True)
    t.start()

    httpd = ThreadingHTTPServer(("0.0.0.0", port), make_handler(manager))
    httpd.daemon_threads = True
    lan_ip = get_lan_ip()
    print("=" * 60)
    print("  ليلة العائلة (Family Night) - خادم اللعبة الجماعية")
    print("=" * 60)
    print(f"  شاشة المضيف (التلفاز / اللابتوب): http://localhost:{port}/host")
    print(f"  صفحة دخول اللاعبين (الواي فاي):  http://{lan_ip}:{port}/play")
    print("=" * 60)
    print("  اضغط Ctrl+C لإيقاف الخادم.")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nتم إيقاف خادم اللعبة.")
    finally:
        stop_event.set()
        httpd.server_close()


if __name__ == "__main__":
    chosen_port = int(os.environ.get("PORT", sys.argv[1] if len(sys.argv) > 1 else 8080))
    run_server(chosen_port)
