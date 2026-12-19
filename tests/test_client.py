"""API client: auth, caching, deduplication, retries, error mapping, validation."""

import asyncio

import httpx
import pytest
from conftest import team

from valorant_mcp.errors import AuthError, PlanError, RateLimitError, UnavailableError


async def test_sends_bearer_token_and_parses(api, client):
    route = api.get("/valorant/teams").respond(json=[team(1, "Sentinels", "SEN")])
    teams = await client.search_teams("Sentinels")
    assert teams[0].name == "Sentinels"
    assert route.calls[0].request.headers["Authorization"] == "Bearer test-token"


async def test_cache_avoids_second_request(api, client):
    route = api.get("/valorant/matches/upcoming").respond(json=[])
    await client.matches("upcoming")
    await client.matches("upcoming")
    assert route.call_count == 1


async def test_concurrent_identical_requests_share_one_call(api, client):
    async def slow(_request):
        await asyncio.sleep(0.05)
        return httpx.Response(200, json=[])

    route = api.get("/valorant/matches/running").mock(side_effect=slow)
    await asyncio.gather(*(client.matches("running") for _ in range(5)))
    assert route.call_count == 1


async def test_retries_on_server_error_then_succeeds(api, client):
    route = api.get("/valorant/matches/past")
    route.side_effect = [httpx.Response(503), httpx.Response(200, json=[])]
    assert await client.matches("past") == []
    assert route.call_count == 2


async def test_gives_up_after_retries_on_timeouts(api, client):
    route = api.get("/valorant/matches/past").mock(side_effect=httpx.ReadTimeout("slow"))
    with pytest.raises(UnavailableError, match="timed out"):
        await client.matches("past")
    assert route.call_count == 3  # first try + 2 retries


@pytest.mark.parametrize(
    ("status", "error", "headers"),
    [(401, AuthError, {}), (403, PlanError, {}), (429, RateLimitError, {"Retry-After": "30"})],
)
async def test_http_errors_map_to_readable_errors(api, client, status, error, headers):
    api.get("/valorant/teams").respond(status, headers=headers)
    with pytest.raises(error) as exc:
        await client.search_teams("x")
    assert "test-token" not in str(exc.value)  # never leak the token
    if status == 429:
        assert "30 seconds" in str(exc.value)


async def test_invalid_items_are_skipped_not_fatal(api, client):
    api.get("/valorant/teams").respond(json=[{"id": "not-a-number"}, team(1, "Fnatic", "FNC")])
    teams = await client.search_teams("Fnatic")
    assert [t.name for t in teams] == ["Fnatic"]


async def test_search_retries_other_capitalisations(api, client):
    def by_query(request):
        q = request.url.params["search[name]"]
        return httpx.Response(200, json=[team(1, "Paper Rex", "PRX")] if q == "Paper Rex" else [])

    api.get("/valorant/teams").mock(side_effect=by_query)
    teams = await client.search_teams("paper rex")
    assert teams[0].name == "Paper Rex"
