"""Coach tools over the team analysis (next-phase §E): team_patterns / zone_control / replay_link."""

from __future__ import annotations

import json

from iaserver.analysis.findings import match_brief
from iaserver.coach import persona, tools

from .fixtures import make_data, make_team


def test_team_patterns_default_to_the_users_team():
    data = make_data(you="76561198000000000", team=make_team(you_team="a"))
    result = tools.team_patterns(data)
    assert result["team"] == "a" and result["you"] is True
    assert {item["id"] for item in result["items"]} == {
        "zone_deaths", "zone_lost", "enemy_entry", "commitment"}
    assert result["commit"]["theirs_s"] == 8.0
    other = tools.team_patterns(data, team="b")
    assert other["team"] == "b" and other["you"] is False


def test_team_patterns_without_a_replay_says_so():
    result = tools.team_patterns(make_data())
    assert "error" in result and "replay" in result["error"]


def test_zone_control_counts_the_deaths_per_zone():
    data = make_data(you="76561198000000000", team=make_team())
    result = tools.zone_control(data)
    assert result["team"] == "a"
    assert result["deaths_by_zone"][0] == {"zone": "Mid", "deaths": 2}
    assert result["zone_losses"][0]["round_no"] == 3
    assert result["entries"][0]["enemy_attacked"] is True
    assert result["units"]["commit_metres"] == 13


def test_replay_link_builds_a_deep_link_and_validates_the_round():
    data = make_data()
    link = tools.replay_link(data, 7, 34)
    assert link["url"] == "?tab=replay&round=7&t=34"
    assert link["cite"] == "round 7, second 34"
    assert tools.replay_link(data, 7)["url"] == "?tab=replay&round=7"
    assert "error" in tools.replay_link(data, 0)
    assert "error" in tools.replay_link(data, 99)
    assert "error" in tools.replay_link(data, "nope")
    assert tools.replay_link(data, 3, -5)["second"] == 0


def test_tools_are_json_and_in_the_specs():
    data = make_data(you="76561198000000000", team=make_team())
    names = {spec.name for spec in tools.specs()}
    assert {"team_patterns", "zone_control", "replay_link"} <= names
    payload = json.loads(tools.run_tool(data, "team_patterns", {}))
    assert payload["team"] == "a"
    bad = json.loads(tools.run_tool(data, "replay_link", {"round_no": 7, "second": "x"}))
    assert "error" in bad


def test_brief_and_persona_carry_the_team_level():
    data = make_data(you="76561198000000000", team=make_team())
    brief = match_brief(data)
    assert brief["team"]["team"] == "a"
    assert brief["team"]["items"][0]["id"] == "zone_deaths"
    prompt = persona.system_prompt(data, "Agent")
    assert "team level first" in prompt.lower()
    assert "team_patterns" in prompt and "replay_link" in prompt
    assert "zone_deaths" in prompt          # the brief itself is in the context block
