"""Phase 4 coach API (coach.md §7): access, CSRF, quota, SSE stream, usage rows, export.

Integration: local Supabase + the local bundle (StubReader). The LLM is a FakeProvider.

Every row these tests create is removed in fixture teardown: the seeded match (match_players /
rounds / player_rounds / user_matches cascade), every user they log in as (auth.users ->
profiles -> coach_usage / upload_requests / user_matches), and any redact job the ingest queued.
Leaving a `profiles` row behind breaks later tests: `dbutil.make_job()` falls back to
`(select user_id from profiles limit 1)` when no user is given, so the next match would be
linked to the stale profile (see `.collab/status.md`, 2026-11-21).
"""

from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

import pytest
from psycopg.types.json import Jsonb

from iaserver.coach.llm import FakeProvider, FakeTurn, ToolCall

from . import dbutil
from .apibase import CSRF, STEAM, login as _login, seed_match as _seed_match, user_row as _user

pytestmark = pytest.mark.integration


def _events(text: str) -> list[tuple[str, dict]]:
    out = []
    for block in text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        out.append((lines["event"], json.loads(lines["data"])))
    return out


@pytest.fixture()
def coach_users(pg):
    """`user_row()` that remembers every user it makes, so teardown can drop them all."""
    created: list[str] = []

    def make(steam_id: str, admin: bool = False) -> dict:
        user = _user(pg, steam_id, admin=admin)
        created.append(user["user_id"])
        return user

    yield make
    for user_id in created:
        dbutil.drop_user(pg, user_id)


@pytest.fixture()
def coach_env(app_env, pg, bundle_dir, coach_users):
    payload, match_id = _seed_match(pg, bundle_dir)
    fake = FakeProvider([])
    app_env.app.state.coach_provider_factory = lambda: fake
    app_env.fake = fake
    try:
        yield SimpleNamespace(env=app_env, payload=payload, match_id=match_id, users=coach_users)
    finally:
        # finish_job queues a redact job when a `redactions` row covers a player of the match;
        # it carries no user, so drop it by the match id inside its progress payload.
        pg.execute("delete from jobs where kind = 'redact' and progress @> %s",
                   (Jsonb({"targets": [{"match_id": match_id}]}),))
        pg.execute("delete from matches where match_id = %s", (match_id,))
        pg.execute("delete from coach_usage where match_id = %s", (match_id,))


def _chat(env, match_id, message="How did I play?", headers=CSRF, **extra):
    return env.client.post(f"/matches/{match_id}/chat",
                           json={"message": message, **extra}, headers=headers)


def test_chat_requires_login_csrf_and_access(coach_env, pg):
    env, payload, match_id = coach_env.env, coach_env.payload, coach_env.match_id
    assert _chat(env, match_id).status_code == 401
    user = coach_env.users(STEAM)                 # not linked, did not play
    _login(env, user)
    assert _chat(env, match_id, headers={}).status_code == 403          # CSRF header
    assert _chat(env, match_id).status_code == 403                      # no access
    assert _chat(env, str(uuid.uuid4())).status_code == 404
    assert _chat(env, "not-a-uuid").status_code == 400
    assert _chat(env, match_id, message="").status_code == 422
    assert pg.execute("select count(*) as n from coach_usage where user_id = %s",
                      (user["user_id"],)).fetchone()["n"] == 0


def test_chat_streams_and_records_usage(coach_env, pg):
    env, payload, match_id = coach_env.env, coach_env.payload, coach_env.match_id
    user = coach_env.users(STEAM)
    pg.execute("insert into user_matches (user_id, match_id) values (%s, %s)",
               (user["user_id"], match_id))
    _login(env, user)
    env.fake.turns = [FakeTurn(tool_calls=[ToolCall("scoreboard", {})], input_tokens=50,
                               output_tokens=3),
                      FakeTurn(text=["ADR ", "is fine."], input_tokens=80, output_tokens=9)]
    r = _chat(env, match_id, history=[{"role": "user", "text": "hi"},
                                      {"role": "assistant", "text": "hello"}])
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    events = _events(r.text)
    assert [e for e, _ in events] == ["meta", "tool", "delta", "delta", "done"]
    assert events[0][1]["coach"] == env.settings.coach_name and events[0][1]["you"] is None
    row = pg.execute("select * from coach_usage where user_id = %s",
                     (user["user_id"],)).fetchone()
    assert row["status"] == "done" and row["provider"] == "fake"
    assert (row["input_tokens"], row["output_tokens"], row["tool_calls"]) == (130, 12, 1)
    assert row["latency_ms"] is not None and str(row["match_id"]) == match_id
    # nothing that identifies a player by steam id reaches the provider
    seen = env.fake.seen_text()
    for p in payload["players"]:
        assert p["steam_id"] not in seen
    assert payload["match"]["dem_sha256"] not in seen
    usage = env.client.get("/me/coach/usage").json()
    assert usage["used"] == 1 and usage["limit"] == env.settings.coach_messages_per_day


def test_player_in_match_can_chat_and_is_you(coach_env, pg):
    env, payload, match_id = coach_env.env, coach_env.payload, coach_env.match_id
    steam_id = payload["players"][0]["steam_id"]
    user = coach_env.users(steam_id)
    _login(env, user)
    env.fake.turns = [FakeTurn(text=["ok"])]
    events = _events(_chat(env, match_id).text)
    assert events[0][1]["you"].startswith("P")
    assert "The user is P" in env.fake.requests[0]["system"]


def test_redacted_player_cannot_chat_and_is_hidden(coach_env, pg):
    env, payload, match_id = coach_env.env, coach_env.payload, coach_env.match_id
    target = payload["players"][1]
    pg.execute("update match_players set redacted = true where match_id = %s and steam_id = %s",
               (match_id, target["steam_id"]))
    _login(env, coach_env.users(target["steam_id"]))
    assert _chat(env, match_id).status_code == 403
    uploader = coach_env.users(STEAM)
    pg.execute("insert into user_matches (user_id, match_id) values (%s, %s)",
               (uploader["user_id"], match_id))
    _login(env, uploader)
    env.fake.turns = [FakeTurn(tool_calls=[ToolCall("scoreboard", {}), ToolCall("kills", {}),
                                           ToolCall("sql", {"query": "select * from players"})]),
                      FakeTurn(text=["ok"])]
    assert _events(_chat(env, match_id).text)[-1][0] == "done"
    seen = env.fake.seen_text()
    assert target["name"] not in seen and target["steam_id"] not in seen
    exported = env.client.get(f"/matches/{match_id}/export?format=json").text
    assert target["name"] not in exported and target["steam_id"] not in exported


def test_load_failure_marks_the_usage_row_failed(coach_env, pg, monkeypatch):
    """R139: a failed MatchData.load must not leave the quota row `running` for 24 h."""
    from iaserver.coach.data import MatchData

    env, match_id = coach_env.env, coach_env.match_id
    user = coach_env.users(STEAM)
    pg.execute("insert into user_matches (user_id, match_id) values (%s, %s)",
               (user["user_id"], match_id))
    _login(env, user)

    def broken(cls, db, reader, match, you_steam_id=None):
        db.execute("select 1 / 0")        # aborts the connection's transaction (the real case)
        raise RuntimeError("boom")

    monkeypatch.setattr(MatchData, "load", classmethod(broken))
    r = _chat(env, match_id)
    assert r.status_code == 500 and r.json()["detail"] == "coach error"
    row = pg.execute("select status, error_code from coach_usage where user_id = %s",
                     (user["user_id"],)).fetchone()
    assert (row["status"], row["error_code"]) == ("failed", "internal_error")
    assert env.client.get("/me/coach/usage").json()["used"] == 1


def test_reader_error_still_streams_without_the_kill_feed(coach_env, pg):
    """The Parquet reader is optional: a reader failure must not fail the chat."""
    env, match_id = coach_env.env, coach_env.match_id
    user = coach_env.users(STEAM)
    pg.execute("insert into user_matches (user_id, match_id) values (%s, %s)",
               (user["user_id"], match_id))
    _login(env, user)

    class BrokenReader:
        def read(self, *args, **kwargs):
            raise RuntimeError("no R2 today")

        def close(self):
            pass

    env.app.state.reader = BrokenReader()
    env.fake.turns = [FakeTurn(text=["ok"])]
    events = _events(_chat(env, match_id).text)
    assert events[-1][0] == "done"
    assert '"kill_feed_available": false' in env.fake.seen_text()
    row = pg.execute("select status from coach_usage where user_id = %s",
                     (user["user_id"],)).fetchone()
    assert row["status"] == "done"


def test_death_context_tool_over_the_api(coach_env, pg):
    """The API path loads the replay + rating_events, so `death_context` has real data."""
    env, payload, match_id = coach_env.env, coach_env.payload, coach_env.match_id
    user = coach_env.users(payload["players"][0]["steam_id"])
    _login(env, user)
    env.fake.turns = [FakeTurn(tool_calls=[ToolCall("death_context", {"player": "P1"})]),
                      FakeTurn(text=["ok"])]
    events = _events(_chat(env, match_id).text)
    assert [e for e, _ in events] == ["meta", "tool", "delta", "done"]
    seen = env.fake.seen_text()
    assert '"untraded"' in seen and '"worst_deaths"' in seen
    assert '"error"' not in seen.split("death_context")[1][:400]
    for p in payload["players"]:
        assert p["steam_id"] not in seen


def test_death_context_after_a_redacted_bundle(coach_env, pg, bundle_dir, tmp_path, settings):
    """R140/R142: with pseudonymised ids nothing is guessed; the hidden player is refused."""
    import shutil

    from iaserver.coach.data import MatchData
    from iaserver.pipeline.redact import pseudonym, redact_bundle

    from .apibase import StubReader

    env, payload, match_id = coach_env.env, coach_env.payload, coach_env.match_id
    labels = MatchData.label_map(payload["players"])
    viewer = payload["players"][0]
    viewer_label = labels[viewer["steam_id"]]
    enemies = [p for p in payload["players"] if p["team"] != viewer["team"]]
    hidden = enemies[0]
    assert labels[hidden["steam_id"]] != viewer_label
    user = coach_env.users(viewer["steam_id"])
    _login(env, user)
    copy = tmp_path / "redacted-bundle"
    shutil.copytree(bundle_dir, copy)
    salt = settings.redaction_salt.get_secret_value()
    assert redact_bundle(copy, [p["steam_id"] for p in enemies], salt)
    env.app.state.reader = StubReader(copy)
    for enemy in enemies:
        pg.execute("update match_players set redacted = true where match_id = %s and steam_id = %s",
                   (match_id, enemy["steam_id"]))
    env.fake.turns = [
        FakeTurn(tool_calls=[ToolCall("death_context", {"player": labels[hidden["steam_id"]]}),
                             ToolCall("death_context", {"player": viewer_label})]),
        FakeTurn(text=["ok"]),
    ]
    assert _events(_chat(env, match_id).text)[-1][0] == "done"
    results = [json.loads(r.content) for m in env.fake.requests[-1]["messages"]
               for r in m.tool_results]
    refused, teammate = results
    assert "hidden player" in refused["error"]
    assert hidden["name"] not in env.fake.seen_text()
    for enemy in enemies:
        assert pseudonym(enemy["steam_id"], salt) not in env.fake.seen_text()
    # every killer is a pseudonym now: those deaths are "unknown", never untraded
    assert teammate["deaths"] >= 1 and teammate["unknown"] >= teammate["deaths"] - 1
    assert teammate["untraded"] <= 1          # at most a world death, which is decided
    assert all(d["traded"] is None for d in teammate["worst_deaths"] if d["killer"] is None)


def test_daily_quota(coach_env, pg):
    env, payload, match_id = coach_env.env, coach_env.payload, coach_env.match_id
    env.app.state.settings = env.settings.model_copy(update={"coach_messages_per_day": 2})
    user = coach_env.users(STEAM)
    pg.execute("insert into user_matches (user_id, match_id) values (%s, %s)",
               (user["user_id"], match_id))
    _login(env, user)
    env.fake.turns = [FakeTurn(error="provider_error"), FakeTurn(text=["second"])]
    first = _events(_chat(env, match_id).text)
    assert first[-1][0] == "error" and first[-1][1]["code"] == "provider_error"
    assert _events(_chat(env, match_id).text)[-1][0] == "done"
    third = _chat(env, match_id)
    assert third.status_code == 429 and third.json()["code"] == "quota_exceeded"
    rows = pg.execute("select status, error_code from coach_usage where user_id = %s "
                      "order by id", (user["user_id"],)).fetchall()
    assert [(r["status"], r["error_code"]) for r in rows] == [("failed", "provider_error"),
                                                              ("done", None)]
    usage = env.client.get("/me/coach/usage").json()
    assert usage["used"] == 2 and usage["resets_at"]


def test_export_formats(coach_env):
    env, payload, match_id = coach_env.env, coach_env.payload, coach_env.match_id
    r = env.client.get(f"/matches/{match_id}/export")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    body = r.json()
    assert body["schema"] == "impactagent.match_export/v1" and len(body["players"]) == 10
    assert payload["match"]["dem_sha256"] not in r.text
    for p in payload["players"]:
        assert p["steam_id"] not in r.text
    md = env.client.get(f"/matches/{match_id}/export?format=md")
    assert md.status_code == 200 and md.text.startswith("# Match export")
    assert env.client.get(f"/matches/{match_id}/export?format=xml").status_code == 422
