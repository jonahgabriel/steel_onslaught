"""Local captain restarts, retry safety, and journal privacy."""

import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import human
import pytest

pytestmark = pytest.mark.integration
BLUE = dict(seed=3, terrain="screens", mapSeed=1003, veil=True, side="blue", kit="Plating")


def post(games, command, **data):
    return json.loads(json.dumps(games.handle("/api/" + command, data)))


def test_resume_in_fresh_session_preserves_ownership_and_answer(tmp_path, monkeypatch):
    path = tmp_path / "match.db"
    with closing(human.Games(path)) as games:
        start = post(games, "start", **BLUE)
        token = start["id"]
        lock = dict(id=token, turn=1, orders=start["suggested"])
        # Separate requests to ThreadingHTTPServer can use different threads.
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(post, games, "lock", **lock) for _ in range(2)]
        current, retry = [future.result() for future in results]
        assert current == retry and current["turn"] == 2
        assert not {"rounds", "orders", "kits", "views", "events", "context"} & current.keys()
        assert set(current["actions"]) == set(current["own"])
        assert all(unit.startswith("blue-") for unit in current["own"])
    assert token.encode() not in path.read_bytes()
    assert human.captain_match_id(token).encode() in path.read_bytes()

    monkeypatch.setitem(human.CFG, "sight", 123)
    monkeypatch.setitem(human.PILOTS["mobile"], "releaseTurn", 9)
    with closing(human.Games(path, legacy=True)) as games:
        # Switching the default referee cannot downgrade a stored match.
        assert post(games, "current", id=token) == current
        assert games.games[token].session is not None
        assert post(games, "lock", **lock) == current
        assert post(games, "current", id=token, side="red") == current
        with pytest.raises(ValueError):
            post(games, "lock", id=token, turn=1, orders={})
        with pytest.raises(ValueError):
            post(games, "finish", **lock)
        for bad in (None, token + "x", "a" * len(token), human.captain_match_id(token)):
            with pytest.raises(ValueError, match="local match"):
                post(games, "current", id=bad)


def test_fork_restores_its_own_pivot_and_exact_finish_receipt_after_restart(tmp_path):
    path = tmp_path / "match.db"
    with closing(human.Games(path)) as games:
        source = post(games, "watch", **BLUE)
        fork = post(games, "branch", id=source["id"], turn=5)
        assert fork["id"] != source["id"]
        assert source["winner"] == "red"
    with closing(human.Games(path)) as games:
        assert post(games, "current", id=fork["id"]) == fork
        finish = dict(id=fork["id"], turn=5, orders=fork["restore"] | {"blue-2": "Guard 29,23"})
        changed = post(games, "finish", **finish)
        assert changed["winner"] == "blue"
    with closing(human.Games(path)) as games:
        assert post(games, "finish", **finish) == changed
        assert post(games, "current", id=source["id"]) == source
        with pytest.raises(ValueError):
            post(games, "finish", id=fork["id"], turn=5, orders=fork["restore"])


@pytest.mark.parametrize("finish", [False, True])
def test_restart_after_human_lock_never_invents_authorization(tmp_path, finish):
    path = tmp_path / "match.db"
    with closing(human.Games(path)) as games:
        first = post(games, "start", **BLUE)
        token = first["id"]
        own = first["suggested"]
        game = games.games[token]
        game.session.submit(
            "blue",
            own,
            turn=1,
            command_id=game.finish_id(1) if finish else "team-1-blue",
        )
    with closing(human.Games(path)) as games:
        current = post(games, "current", id=token)
        if finish:
            assert current["winner"] and current["rounds"]
            assert post(games, "finish", id=token, turn=1, orders=own) == current
        else:
            assert current["turn"] == 2 and not current["winner"]
            assert post(games, "lock", id=token, turn=1, orders=own) == current


def test_restart_with_only_rival_lock_waits_for_human(tmp_path):
    path = tmp_path / "match.db"
    with closing(human.Games(path)) as games:
        first = post(games, "start", **BLUE)
        token = first["id"]
        game = games.games[token]
        _, views, menus = game.prepared
        red = human.scripted(game.state, game.draw, "red", views["red"], menus["red"])
        game.session.submit("red", red, turn=1, command_id="team-1-red")
    with closing(human.Games(path)) as games:
        assert post(games, "current", id=token) == first
        result = post(games, "lock", id=token, turn=1, orders=first["suggested"])
        assert result["turn"] == 2


def test_legacy_rollback_stays_in_memory(tmp_path):
    path = tmp_path / "match.db"
    with closing(human.Games(path, legacy=True)) as games:
        game = post(games, "watch", **BLUE)
        assert game["winner"] == "red"
    assert not path.exists()


def test_no_mutable_view_alias_or_private_context_and_eviction(tmp_path, monkeypatch):
    path = tmp_path / "match.db"
    monkeypatch.setitem(human.CFG, "memory", {"private": "unreleased"})
    with closing(human.Games(path)) as games:
        first = games.handle("/api/start", BLUE)
        original = post(games, "current", id=first["id"])
        assert "memory" not in original["draw"]["rules"]
        first["sight"]["contacts"].clear()
        first["draw"]["teams"]["red"]["units"].clear()
        first["board"]["walls"].clear()
        assert post(games, "current", id=first["id"]) == original
        games.games.pop(first["id"]).close()
        assert post(games, "current", id=first["id"]) == original
        with pytest.raises(ValueError) as error:
            post(games, "lock", id=first["id"], turn=1, orders={"blue-1": "untrusted"})
        assert "untrusted" not in str(error.value)
        assert post(games, "current", id=first["id"]) == original


def test_branch_uses_committed_rival_choices_without_requesting_new_decisions(
    tmp_path, monkeypatch
):
    with closing(human.Games(tmp_path / "match.db")) as games:
        source = post(games, "watch", **BLUE)
        original = human.scripted

        def no_rival(state, draw, side, *args, **kwargs):
            assert side == BLUE["side"], "Attempted to ask the rival for a recorded decision"
            return original(state, draw, side, *args, **kwargs)

        monkeypatch.setattr(human, "scripted", no_rival)
        child = post(games, "branch", id=source["id"], turn=5)
        assert child["turn"] == 5
        assert child["scores"] == source["rounds"][4]["before"]["scores"]


@pytest.mark.parametrize("finish", [False, True])
def test_rejected_retry_after_lost_publication_refreshes_captain(monkeypatch, finish):
    with closing(human.Games()) as games:
        start = post(games, "start", **BLUE)
        game = games.games[start["id"]]
        submit = game.finish if finish else game.lock
        orders = start["suggested"]

        def crash(*args):
            raise RuntimeError("lost publication")

        with monkeypatch.context() as patch:
            patch.setattr(game.session, "_publish", crash)
            with pytest.raises(RuntimeError, match="lost publication"):
                submit(1, orders)
        with pytest.raises(ValueError):
            submit(1, {})
        # The rejected call folded a durable outcome before rejecting the conflict.
        assert game.payload()["turn"] == game.session.state.number == 2
        assert game.prepared == game.session.prepared
        assert game.finished_from == ((1, orders) if finish else None)
        submit(1, orders)
        assert game.rounds[0]["turn"] == 1
        if finish:
            assert game.state.winner
        else:
            assert len(game.rounds) == 1 and game.state.number == 2


def test_already_open_captain_refreshes_other_writers_committed_facts(tmp_path):
    path = tmp_path / "shared.db"
    with closing(human.Games(path)) as writer, closing(human.Games(path)) as reader:
        first = post(writer, "start", **BLUE)
        token = first["id"]
        assert post(reader, "current", id=token) == first
        second = post(writer, "lock", id=token, turn=1, orders=first["suggested"])
        assert post(reader, "current", id=token) == second
        with pytest.raises(ValueError):
            post(reader, "lock", id=token, turn=1, orders={})
        assert post(reader, "lock", id=token, turn=1, orders=first["suggested"]) == second
