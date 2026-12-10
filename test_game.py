"""Automated tests for Family Night game engine, QR SVG generator, and HTTP/SSE server."""

import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from qr import render_qr_svg
from server import GameEngine, RoomManager, make_handler


def test_qr_svg() -> None:
    for url in [
        "http://192.168.1.50:8080/play?room=1234",
        "http://192.168.100.245:8080/play?room=9876",
    ]:
        svg = render_qr_svg(url)
        assert svg.startswith("<svg ")
        assert "<rect " in svg
        assert svg.endswith("</svg>")


def test_limits_and_validation() -> None:
    eng = GameEngine(port=8080)
    host = eng.claim_host()

    # Wrong room code
    try:
        eng.join_player("0000", "أحمد")
        assert False, "Should reject wrong room code"
    except ValueError:
        pass

    # Join 1 player and try starting (min is 2)
    p1 = eng.join_player(eng.room_code, "سارة")
    try:
        eng.start_game(host)
        assert False, "Should reject < 2 players"
    except ValueError:
        pass

    # Duplicate name rejected
    try:
        eng.join_player(eng.room_code, "سارة")
        assert False, "Should reject duplicate name"
    except ValueError:
        pass

    # Join up to 10 players
    tokens = [p1["token"]]
    for i in range(2, 11):
        res = eng.join_player(eng.room_code, f"لاعب {i}")
        tokens.append(res["token"])
    assert len(eng.players) == 10

    # 11th player rejected
    try:
        eng.join_player(eng.room_code, "لاعب 11")
        assert False, "Should reject > 10 players"
    except ValueError:
        pass

    # Reconnect with existing token works even at 10 players
    reconn = eng.join_player(eng.room_code, "سارة", token=tokens[0])
    assert reconn["token"] == tokens[0]


def test_individual_full_match() -> None:
    eng = GameEngine(port=8080)
    host = eng.claim_host()
    p1 = eng.join_player(eng.room_code, "علي")
    p2 = eng.join_player(eng.room_code, "نورة")
    p3 = eng.join_player(eng.room_code, "فهد")
    all_p = [p1, p2, p3]

    eng.update_settings(
        host,
        {
            "mode": "individual",
            "total_rounds": 5,
            "enabled_games": ["trivia", "taboo", "charades", "number_guess", "family_vote"],
        },
    )
    eng.start_game(host)
    # Force deterministic schedule covering all 5 games
    with eng.lock:
        eng.round_schedule = ["trivia", "taboo", "charades", "number_guess", "family_vote"]
        eng.current_round = 0
        eng._begin_next_round()

    for r_idx in range(5):
        assert eng.phase == "round_intro"
        eng.advance_phase(host)
        assert eng.phase == "playing"
        gtype = eng.current_game["id"] if isinstance(eng.current_game, dict) else eng.current_game

        # Secret isolation check
        host_state = eng.get_state_for_host()
        assert "answer" not in (host_state.get("round") or {})
        assert "secret_card" not in (host_state.get("round") or {})

        if gtype == "trivia":
            for p in all_p:
                ps = eng.get_state_for_player(p["token"])
                assert "answer" not in ps["round"]
                eng.submit_answer(p["token"], {"option": 0})
            assert eng.phase == "round_result"

        elif gtype in ("taboo", "charades"):
            while eng.phase == "playing":
                active_id = eng.round_data["active_player_id"]
                actor_tok = next(p["token"] for p in all_p if p["player_id"] == active_id)
                guesser_id = next(p["player_id"] for p in all_p if p["player_id"] != active_id)
                for p in all_p:
                    ps = eng.get_state_for_player(p["token"])
                    if p["player_id"] == active_id:
                        assert "secret_card" in ps["round"]
                    else:
                        assert "secret_card" not in ps["round"]
                eng.actor_action(actor_tok, None, "correct", guesser_id=guesser_id)
                eng.actor_action(actor_tok, None, "end_turn")
            assert eng.phase == "round_result"

        elif gtype == "number_guess":
            for idx, p in enumerate(all_p):
                eng.submit_answer(p["token"], {"value": 100 + idx * 10})
            assert eng.phase == "round_result"

        elif gtype == "family_vote":
            for p in all_p:
                eng.submit_answer(p["token"], {"target_id": p1["player_id"]})
            assert eng.phase == "round_result"

        eng.advance_phase(host)

    assert eng.phase == "game_over"


def test_teams_full_match() -> None:
    eng = GameEngine(port=8080)
    host = eng.claim_host()
    p1 = eng.join_player(eng.room_code, "أحمد", team="A")
    p2 = eng.join_player(eng.room_code, "منى", team="A")
    p3 = eng.join_player(eng.room_code, "خالد", team="B")

    eng.update_settings(host, {"mode": "teams", "total_rounds": 3})
    eng.start_game(host)
    with eng.lock:
        eng.round_schedule = ["trivia", "taboo", "charades"]
        eng.current_round = 0
        eng._begin_next_round()

    # Round 1: trivia
    eng.advance_phase(host)
    ans = eng.round_data["answer"]
    eng.submit_answer(p1["token"], {"option": ans})
    eng.submit_answer(p2["token"], {"option": ans})
    eng.submit_answer(p3["token"], {"option": (ans + 1) % 4})
    assert eng.phase == "round_result"
    assert eng.team_scores["A"] > 0
    assert eng.team_scores["B"] == 0

    # Round 2: taboo (2 subturns: Team A then Team B)
    eng.advance_phase(host)
    eng.advance_phase(host)
    assert eng.phase == "playing"
    assert eng.round_data["active_team"] == "A"
    eng.actor_action(None, host, "correct")
    eng.actor_action(None, host, "end_turn")
    assert eng.phase == "playing"
    assert eng.round_data["active_team"] == "B"
    eng.actor_action(None, host, "foul")
    eng.actor_action(None, host, "end_turn")
    assert eng.phase == "round_result"

    # Round 3: charades
    eng.advance_phase(host)
    eng.advance_phase(host)
    while eng.phase == "playing":
        eng.actor_action(None, host, "correct")
        eng.actor_action(None, host, "end_turn")
    assert eng.phase == "round_result"
    eng.advance_phase(host)
    assert eng.phase == "game_over"


def test_http_and_sse_smoke() -> None:
    manager = RoomManager(port=0)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(manager))
    port = httpd.server_address[1]
    manager.port = port
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        for path in [
            "/",
            "/host",
            "/play",
            "/health",
            "/manifest.webmanifest",
            "/sw.js",
            "/static/styles.css",
            "/static/host.js",
            "/static/play.js",
            "/static/pwa.js",
            "/static/icon.svg",
            "/api/qr.svg",
        ]:
            with urllib.request.urlopen(base + path, timeout=3) as resp:
                assert resp.status == 200

        # Claim room 1 & room 2 independently
        def post_json(path: str, data: dict, headers: dict | None = None) -> dict:
            hdrs = {"Content-Type": "application/json", **(headers or {})}
            req = urllib.request.Request(
                base + path,
                data=json.dumps(data).encode("utf-8"),
                headers=hdrs,
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=3) as resp:
                return json.loads(resp.read().decode("utf-8"))

        claim1 = post_json("/api/host/claim", {})
        claim2 = post_json("/api/host/claim", {})
        assert claim1["ok"] is True and claim2["ok"] is True
        assert claim1["room_code"] != claim2["room_code"]
        room1 = claim1["room_code"]

        # Verify cloud HTTPS forwarded URL generation
        hreq = urllib.request.Request(
            f"{base}/api/state?role=host&room={room1}",
            headers={"Host": "family.example.com", "X-Forwarded-Proto": "https"},
        )
        with urllib.request.urlopen(hreq, timeout=3) as resp:
            hst = json.loads(resp.read().decode("utf-8"))
            assert hst["join_url"] == f"https://family.example.com/play?room={room1}"

        # Join 2 players via HTTP into room 1
        for name in ["ليلى", "عمر"]:
            jres = post_json("/api/join", {"room_code": room1, "name": name})
            assert jres["ok"] is True

        # Check SSE stream yields initial data event for room 1
        with urllib.request.urlopen(f"{base}/api/events?role=host&room={room1}", timeout=3) as sse:
            line = sse.readline().decode("utf-8")
            assert line.startswith("data: ")
            payload = json.loads(line[len("data: ") :])
            assert len(payload["players"]) == 2
            assert payload["room_code"] == room1
    finally:
        httpd.shutdown()
        httpd.server_close()


if __name__ == "__main__":
    test_qr_svg()
    test_limits_and_validation()
    test_individual_full_match()
    test_teams_full_match()
    test_http_and_sse_smoke()
    print("ALL TESTS PASSED!")
