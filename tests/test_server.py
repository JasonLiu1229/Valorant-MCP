"""End-to-end through the MCP protocol (in-memory client), one test per kind of question."""

import httpx
import pytest
from conftest import match, player, team, tournament
from mcp.client import Client

from valorant_mcp import server

SEN = team(1, "Sentinels", "SEN")
G2 = team(2, "G2 Esports", "G2")
FNC = team(3, "Fnatic", "FNC")

TOURNAMENTS_UPCOMING = [
    tournament(10, "Group Stage", "VCT Americas", "Kickoff 2027", "2027-01-15T18:00:00Z", "2027-02-01T00:00:00Z", "s"),
    tournament(11, "Group Stage", "VCT EMEA", "Kickoff 2027", "2027-01-14T16:00:00Z", "2027-01-31T00:00:00Z", "s"),
    tournament(12, "Main Event", "Winter Invitational", "2026", "2026-12-28T15:00:00Z", "2027-01-03T00:00:00Z", "a"),
]


async def call(tool: str, args: dict | None = None):
    async with Client(server.mcp) as c:
        return await c.call_tool(tool, args or {})


def text(result) -> str:
    return "\n".join(block.text for block in result.content if hasattr(block, "text"))


# ------------------------------------------------------------------ discovery


async def test_lists_six_read_only_tools():
    async with Client(server.mcp) as c:
        tools = (await c.list_tools()).tools
    assert {t.name for t in tools} == {
        "find_nearest_tournament",
        "get_team_next_match",
        "get_team_recent_results",
        "get_live_matches",
        "get_upcoming_matches",
        "get_player",
    }
    for t in tools:
        assert t.annotations.read_only_hint is True
        assert t.annotations.destructive_hint is False
        assert t.description  # Claude needs a description to pick the tool


# ----------------------------------------------------- "nearest tournament"


async def test_nearest_official_vct_is_kickoff(api, client):
    api.get("/valorant/tournaments/running").respond(json=[])
    api.get("/valorant/tournaments/upcoming").respond(json=TOURNAMENTS_UPCOMING)
    result = await call("find_nearest_tournament", {"scope": "official_vct"})
    out = text(result)
    assert not result.is_error
    assert out.startswith("Nearest official VCT Valorant tournament:\nVCT Kickoff 2027")
    assert "Regions: Americas, EMEA" in out
    assert "Winter Invitational" not in out


async def test_nearest_tournament_includes_a_tier(api, client):
    api.get("/valorant/tournaments/running").respond(json=[])
    upcoming = api.get("/valorant/tournaments/upcoming").respond(json=TOURNAMENTS_UPCOMING)
    out = text(await call("find_nearest_tournament", {"scope": "a_tier_and_above"}))
    assert out.startswith("Nearest S/A-tier Valorant tournament:\nWinter Invitational 2026")
    assert "After that:\nVCT Kickoff 2027" in out
    assert upcoming.calls[0].request.url.params["filter[tier]"] == "s,a"


async def test_nearest_tournament_when_nothing_scheduled(api, client):
    api.get("/valorant/tournaments/running").respond(json=[])
    api.get("/valorant/tournaments/upcoming").respond(json=[])
    out = text(await call("find_nearest_tournament", {"scope": "official_vct"}))
    assert "No ongoing or upcoming official VCT Valorant tournaments" in out


async def test_rejects_unknown_scope(client):
    result = await call("find_nearest_tournament", {"scope": "best_ones"})
    assert result.is_error


# ------------------------------------------------------- team's next match


async def test_team_next_match_with_known_opponent(api, client):
    api.get("/valorant/teams").respond(json=[SEN])
    api.get("/valorant/matches/running").respond(json=[])
    api.get("/valorant/matches/upcoming").respond(
        json=[match(100, [SEN, G2], "2027-01-16T21:00:00Z"), match(101, [SEN], "2027-01-20T21:00:00Z")]
    )
    out = text(await call("get_team_next_match", {"team": "Sentinels"}))
    assert "Team: Sentinels (SEN)" in out
    assert "Next match:\nOpponent: G2 Esports" in out
    assert "Sat 16 Jan 2027, 21:00 UTC" in out
    assert "Bo3" in out
    assert "Tournament: VCT Americas Kickoff 2027 · Playoffs" in out
    assert "Sentinels vs TBD (to be decided)" in out  # the later match


async def test_team_next_match_opponent_tbd(api, client):
    api.get("/valorant/teams").respond(json=[FNC])
    api.get("/valorant/matches/running").respond(json=[])
    api.get("/valorant/matches/upcoming").respond(json=[match(200, [FNC], "2027-01-14T17:00:00Z", league="VCT EMEA")])
    out = text(await call("get_team_next_match", {"team": "fnc"}))
    assert "Opponent: TBD (to be decided)" in out
    assert "VCT EMEA Kickoff 2027" in out


async def test_team_with_no_scheduled_matches(api, client):
    api.get("/valorant/teams").respond(json=[FNC])
    api.get("/valorant/matches/running").respond(json=[])
    api.get("/valorant/matches/upcoming").respond(json=[])
    out = text(await call("get_team_next_match", {"team": "Fnatic"}))
    assert "No upcoming match is scheduled" in out


async def test_unknown_team_is_a_clear_error(api, client):
    api.get("/valorant/teams").respond(json=[])
    result = await call("get_team_next_match", {"team": "Nonexistent Squad"})
    assert result.is_error
    assert "No Valorant team named 'Nonexistent Squad'" in text(result)


async def test_blank_team_name_is_rejected(client):
    result = await call("get_team_next_match", {"team": "   "})
    assert result.is_error
    assert "Please give a team name" in text(result)


async def test_live_match_shows_score_and_stream(api, client):
    api.get("/valorant/teams").respond(json=[SEN])
    api.get("/valorant/matches/running").respond(
        json=[match(300, [SEN, G2], "2026-12-19T11:00:00Z", status="running", results=[(1, 1), (2, 0)])]
    )
    api.get("/valorant/matches/upcoming").respond(json=[])
    out = text(await call("get_team_next_match", {"team": "SEN"}))
    assert "LIVE NOW" in out
    assert "Score: Sentinels 1–0 G2 Esports" in out
    assert "Watch: https://twitch.tv/valorant" in out


# ------------------------------------------------------------------- results


async def test_recent_results(api, client):
    api.get("/valorant/teams").respond(json=[SEN])
    api.get("/valorant/matches/past").respond(
        json=[
            match(400, [SEN, G2], "2026-12-10T18:00:00Z", status="finished", results=[(1, 2), (2, 1)], winner_id=1),
            match(401, [FNC, SEN], "2026-12-05T18:00:00Z", status="finished", results=[(3, 2), (1, 0)], winner_id=3),
        ]
    )
    out = text(await call("get_team_recent_results", {"team": "Sentinels", "limit": 5}))
    assert "Last 2 matches: 1W–1L" in out
    assert "W 2–1 vs G2 Esports" in out
    assert "L 0–2 vs Fnatic" in out


# ------------------------------------------------------------------- player


async def test_player_lookup_lists_team(api, client):
    api.get("/valorant/players").respond(
        json=[player(7, "TenZ", SEN, first_name="Tyson", last_name="Ngo", nationality="CA", role="duelist")]
    )
    out = text(await call("get_player", {"name": "tenz"}))
    assert "Player: TenZ" in out
    assert "Team: Sentinels (SEN)" in out
    assert "Real name: Tyson Ngo" in out


async def test_player_without_team(api, client):
    api.get("/valorant/players").respond(json=[player(8, "Ghost", None)])
    out = text(await call("get_player", {"name": "Ghost"}))
    assert "no current team" in out


# ------------------------------------------------------------ errors & setup


async def test_missing_token_explains_setup(monkeypatch):
    server.set_client(None)
    monkeypatch.setenv("PANDASCORE_TOKEN", "")
    result = await call("get_live_matches")
    assert result.is_error
    assert "PANDASCORE_TOKEN is not set" in text(result)


async def test_bad_token_is_reported_cleanly(api, client):
    api.get("/valorant/matches/running").respond(401)
    result = await call("get_live_matches")
    assert result.is_error
    assert "rejected the API token" in text(result)
    assert "test-token" not in text(result)


async def test_unexpected_bug_is_hidden_behind_short_message(api, client, monkeypatch):
    async def boom(*_a, **_k):
        raise RuntimeError("secret internals")

    monkeypatch.setattr(client, "matches", boom)
    result = await call("get_live_matches")
    assert result.is_error
    assert "Unexpected internal error" in text(result)
    assert "secret internals" not in text(result)


@pytest.mark.parametrize("limit", [0, 99])
async def test_limits_are_validated(client, limit):
    result = await call("get_upcoming_matches", {"limit": limit})
    assert result.is_error


async def test_upcoming_schedule_filters_window_and_tier(api, client):
    api.get("/valorant/matches/upcoming").respond(
        json=[
            match(500, [SEN, G2], "2026-12-21T18:00:00Z", tier="a"),
            match(501, [FNC, G2], "2026-12-22T18:00:00Z", tier="c"),
            match(502, [SEN, FNC], "2027-02-01T18:00:00Z", tier="s"),
        ]
    )
    out = text(await call("get_upcoming_matches", {"days": 7}))
    assert "Sentinels vs G2 Esports" in out
    assert "Fnatic vs G2 Esports" not in out  # tier C
    assert "Sentinels vs Fnatic" not in out  # outside 7 days


async def test_network_failure_after_retries(api, client):
    api.get("/valorant/matches/running").mock(side_effect=httpx.ConnectError("down"))
    result = await call("get_live_matches")
    assert result.is_error
    assert "not reachable" in text(result)
