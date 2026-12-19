"""Shared fixtures: a frozen clock, a test client and builders for fake
PandaScore JSON that follows the documented response format."""

from datetime import UTC, datetime
from typing import Any

import pytest
import respx

from valorant_mcp import events, server
from valorant_mcp.pandascore import PandaScoreClient

BASE = "https://api.pandascore.co"
NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def frozen_now(monkeypatch):
    monkeypatch.setattr(events, "utcnow", lambda: NOW)
    return NOW


@pytest.fixture
def api():
    with respx.mock(base_url=BASE, assert_all_called=False) as mock:
        yield mock


@pytest.fixture
async def client():
    c = PandaScoreClient(token="test-token", base_url=BASE, retry_backoff_s=0)
    server.set_client(c)
    yield c
    server.set_client(None)
    await c.aclose()


# ------------------------------------------------------------------ builders


def team(id: int, name: str, acronym: str | None = None) -> dict[str, Any]:
    return {"id": id, "name": name, "acronym": acronym, "slug": name.lower().replace(" ", "-"), "location": None}


def tournament(
    id: int,
    name: str,
    league: str,
    serie: str,
    begin: str,
    end: str | None,
    tier: str = "a",
    serie_id: int | None = None,
) -> dict[str, Any]:
    return {
        "id": id,
        "name": name,
        "begin_at": begin,
        "end_at": end,
        "tier": tier,
        "has_bracket": True,
        "league": {"id": hash(league) % 10_000, "name": league},
        "serie": {"id": serie_id or id * 10, "full_name": serie, "name": None, "year": 2027},
    }


def match(
    id: int,
    teams: list[dict[str, Any]],
    begin: str | None,
    *,
    league: str = "VCT Americas",
    serie: str = "Kickoff 2027",
    stage: str = "Playoffs",
    tier: str = "s",
    status: str = "not_started",
    results: list[tuple[int, int]] | None = None,
    winner_id: int | None = None,
    bo: int = 3,
) -> dict[str, Any]:
    return {
        "id": id,
        "name": " vs ".join(t["name"] for t in teams) or "TBD",
        "status": status,
        "begin_at": begin,
        "scheduled_at": begin,
        "end_at": None,
        "number_of_games": bo,
        "match_type": "best_of",
        "opponents": [{"type": "Team", "opponent": t} for t in teams],
        "results": [{"team_id": tid, "score": s} for tid, s in (results or [])],
        "winner_id": winner_id,
        "league": {"id": 1, "name": league},
        "serie": {"id": 2, "full_name": serie, "name": None, "year": 2027},
        "tournament": {"id": 3, "name": stage, "tier": tier},
        "streams_list": [{"raw_url": "https://twitch.tv/valorant", "language": "en", "main": True, "official": True}],
    }


def player(id: int, name: str, team_obj: dict[str, Any] | None, **extra: Any) -> dict[str, Any]:
    return {
        "id": id,
        "name": name,
        "first_name": extra.get("first_name"),
        "last_name": extra.get("last_name"),
        "nationality": extra.get("nationality"),
        "role": extra.get("role"),
        "active": extra.get("active", True),
        "current_team": team_obj,
    }
