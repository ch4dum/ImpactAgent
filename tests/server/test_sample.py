"""The public sample match (next-phase §A): `GET /sample` and the anonymous coach budget.

The landing page must show a real match without sign-in, including the coach, without opening the
coach on every unlisted match. These tests cover both sides of that line and check that no steam
id leaves the new public endpoint.

Integration: local Supabase + the local bundle; the LLM is a FakeProvider.
"""

from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

import pytest
from psycopg.types.json import Jsonb

from iaserver.api.ratelimit import DailyLimiter, rate_key
from iaserver.coach.llm import FakeProvider, FakeTurn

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
def sample_env(app_env, pg, bundle_dir):
    payload, match_id = _seed_match(pg, bundle_dir)
    fake = FakeProvider([FakeTurn(text=["The mid read was late."], input_tokens=5,
                                  output_tokens=6)])
    app_env.app.state.coach_provider_factory = lambda: fake
    app_env.fake = fake
    app_env.app.state.settings = app_env.settings.model_copy(
        update={"sample_match_id": match_id, "sample_coach_messages_per_day": 1})
    app_env.app.state.sample_coach_limiter = DailyLimiter(1)
    try:
        yield SimpleNamespace(env=app_env, payload=payload, match_id=match_id)
    finally:
        pg.execute("delete from jobs where kind = 'redact' and progress @> %s",
                   (Jsonb({"targets": [{"match_id": match_id}]}),))
        pg.execute("delete from coach_usage where match_id = %s", (match_id,))
        pg.execute("delete from matches where match_id = %s", (match_id,))


def _chat(env, match_id, message="Why did we lose mid?"):
    return env.client.post(f"/matches/{match_id}/chat", json={"message": message}, headers=CSRF)


def test_sample_is_public_and_carries_no_steam_ids(sample_env):
    env = sample_env.env
    response = env.client.get("/sample")
    assert response.status_code == 200
    body = response.json()
    assert body["match"]["match_id"] == sample_env.match_id
    assert {p["label"] for p in body["players"]} == {f"P{i}" for i in range(1, 11)}
    assert all(p["steam_id"] is None for p in body["players"])
    for player in sample_env.payload["players"]:
        assert str(player["steam_id"]) not in response.text


def test_sample_is_404_without_configuration(sample_env):
    env = sample_env.env
    env.app.state.settings = env.settings.model_copy(update={"sample_match_id": ""})
    assert env.client.get("/sample").status_code == 404
    env.app.state.settings = env.settings.model_copy(
        update={"sample_match_id": str(uuid.uuid4())})
    assert env.client.get("/sample").status_code == 404


def test_anonymous_coach_works_only_on_the_sample_and_has_a_daily_budget(sample_env, pg):
    env = sample_env.env
    first = _chat(env, sample_env.match_id)
    assert first.status_code == 200
    assert first.headers["content-type"].startswith("text/event-stream")
    events = _events(first.text)
    assert events[0][0] == "meta" and events[0][1]["you"] is None
    assert events[-1][0] == "done"
    # no user -> no coach_usage row (the per-IP counter is the budget)
    assert pg.execute("select count(*) as n from coach_usage where match_id = %s",
                      (sample_env.match_id,)).fetchone()["n"] == 0

    second = _chat(env, sample_env.match_id)
    assert second.status_code == 429
    assert second.json()["code"] == "quota_exceeded"

    # a different match: anonymous access is still closed
    env.app.state.settings = env.settings.model_copy(
        update={"sample_match_id": str(uuid.uuid4())})
    env.app.state.sample_coach_limiter = DailyLimiter(5)
    assert _chat(env, sample_env.match_id).status_code == 401


def test_the_anonymous_coach_also_has_a_global_daily_cap(sample_env, pg):
    env = sample_env.env
    env.app.state.sample_coach_total = DailyLimiter(1)
    env.app.state.sample_coach_limiter = DailyLimiter(5)
    assert _chat(env, sample_env.match_id).status_code == 200
    # a fresh per-IP budget must not get past the global ceiling
    env.app.state.sample_coach_limiter = DailyLimiter(5)
    blocked = _chat(env, sample_env.match_id)
    assert blocked.status_code == 429
    assert "busy today" in blocked.json()["detail"]


def test_a_per_ip_blocked_request_does_not_drain_the_global_cap(sample_env, pg):
    """Review R174: budgets are checked before either counter is incremented."""
    env = sample_env.env
    env.fake.turns = [FakeTurn(text=["ok"], input_tokens=1, output_tokens=1)] * 3
    env.app.state.sample_coach_total = DailyLimiter(2)
    env.app.state.sample_coach_limiter = DailyLimiter(1)
    assert _chat(env, sample_env.match_id).status_code == 200
    assert _chat(env, sample_env.match_id).status_code == 429     # this IP's budget
    # a different /64 gets its own per-IP budget; the global counter must be only 1 of 2
    env.app.state.sample_coach_limiter = DailyLimiter(1)
    assert _chat(env, sample_env.match_id).status_code == 200


def test_rate_key_groups_ipv6_by_64():
    assert rate_key("203.0.113.7") == "203.0.113.7"
    assert rate_key("2001:db8::1") == "2001:db8::/64"
    assert rate_key("2001:db8::ffff") == "2001:db8::/64"
    assert rate_key("::ffff:203.0.113.7") == "203.0.113.7"   # IPv4-mapped, not ::/64
    assert rate_key("not-an-ip") == "not-an-ip"


def test_the_sample_does_not_open_the_coach_to_a_signed_in_outsider(sample_env, pg):
    env = sample_env.env
    user = _user(pg, STEAM)
    try:
        _login(env, user)
        assert _chat(env, sample_env.match_id).status_code == 403
        assert pg.execute("select count(*) as n from coach_usage where user_id = %s",
                          (user["user_id"],)).fetchone()["n"] == 0
    finally:
        dbutil.drop_user(pg, user["user_id"])
