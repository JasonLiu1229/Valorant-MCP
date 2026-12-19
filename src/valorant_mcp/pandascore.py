"""Async client for the PandaScore REST API (Valorant endpoints only).

All HTTP lives here. The tools in server.py never see raw HTTP: they get
validated models back, or a PandaScoreError with a readable message.

Features:
- one shared connection pool (keep-alive)
- TTL cache per endpoint type
- identical requests that run at the same time share one HTTP call
- retries with backoff on timeouts, network errors and 5xx responses
- items that fail validation are skipped and logged instead of failing the call
"""

import asyncio
import logging
from typing import Any, Literal, TypeVar
from urllib.parse import urlencode

import httpx
from pydantic import BaseModel, ValidationError

from .cache import TTLCache
from .errors import (
    AuthError,
    NotFoundError,
    PandaScoreError,
    PlanError,
    RateLimitError,
    UnavailableError,
)
from .models import Match, Player, Team, Tournament

log = logging.getLogger(__name__)

M = TypeVar("M", bound=BaseModel)
MatchKind = Literal["running", "upcoming", "past"]
TournamentKind = Literal["running", "upcoming"]

# How long each kind of data stays fresh, in seconds.
TTL = {
    "running": 30,  # live scores change fast
    "upcoming": 120,
    "past": 300,
    "tournaments": 600,
    "search": 3600,  # team and player names rarely change
}

_RETRY_STATUSES = {500, 502, 503, 504}


class PandaScoreClient:
    def __init__(
        self,
        token: str,
        base_url: str = "https://api.pandascore.co",
        timeout_s: float = 10.0,
        max_retries: int = 2,
        retry_backoff_s: float = 0.5,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._http = httpx.AsyncClient(
            base_url=base_url,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
                "User-Agent": "valorant-mcp/0.1",
            },
            timeout=timeout_s,
            transport=transport,
        )
        self._max_retries = max_retries
        self._retry_backoff_s = retry_backoff_s
        self._cache = TTLCache()
        self._inflight: dict[str, asyncio.Future[Any]] = {}

    async def aclose(self) -> None:
        await self._http.aclose()

    # ------------------------------------------------------------------ public API

    async def matches(
        self,
        kind: MatchKind,
        team_id: int | None = None,
        per_page: int = 50,
    ) -> list[Match]:
        params: dict[str, Any] = {"per_page": per_page}
        params["sort"] = "-begin_at" if kind == "past" else "begin_at"
        if team_id is not None:
            params["filter[opponent_id]"] = team_id
        data = await self._get(f"/valorant/matches/{kind}", params, TTL[kind])
        return _parse_list(Match, data)

    async def tournaments(
        self,
        kind: TournamentKind,
        tiers: list[str] | None = None,
        per_page: int = 100,
    ) -> list[Tournament]:
        params: dict[str, Any] = {"per_page": per_page, "sort": "begin_at"}
        if tiers:
            params["filter[tier]"] = ",".join(tiers)
        data = await self._get(f"/valorant/tournaments/{kind}", params, TTL["tournaments"])
        return _parse_list(Tournament, data)

    async def search_teams(self, query: str) -> list[Team]:
        return await self._search("/valorant/teams", Team, query)

    async def search_players(self, query: str) -> list[Player]:
        return await self._search("/valorant/players", Player, query)

    # ------------------------------------------------------------------ internals

    async def _search(self, path: str, model: type[M], query: str) -> list[M]:
        """Substring search on name. PandaScore's search is case-sensitive, so
        try the query as typed, then common capitalisations, and stop at the
        first that finds something."""
        variants = list(dict.fromkeys([query, query.title(), query.upper(), query.lower()]))
        for variant in variants:
            data = await self._get(path, {"search[name]": variant, "per_page": 20}, TTL["search"])
            found = _parse_list(model, data)
            if found:
                return found
        return []

    async def _get(self, path: str, params: dict[str, Any], ttl_s: float) -> Any:
        key = f"{path}?{urlencode(sorted(params.items()))}"

        cached = self._cache.get(key)
        if cached is not None:
            return cached

        # If the same request is already running, wait for it instead of sending another.
        pending = self._inflight.get(key)
        if pending is not None:
            return await asyncio.shield(pending)

        future: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._inflight[key] = future
        try:
            data = await self._fetch(path, params)
            self._cache.set(key, data, ttl_s)
            future.set_result(data)
            return data
        except BaseException as exc:
            future.set_exception(exc)
            future.exception()  # mark as retrieved so asyncio doesn't warn when nobody else waited
            raise
        finally:
            self._inflight.pop(key, None)

    async def _fetch(self, path: str, params: dict[str, Any]) -> Any:
        last_problem = "unknown error"
        for attempt in range(self._max_retries + 1):
            if attempt:
                await asyncio.sleep(self._retry_backoff_s * 2 ** (attempt - 1))
            try:
                response = await self._http.get(path, params=params)
            except httpx.TimeoutException:
                last_problem = "request timed out"
                log.warning("PandaScore timeout on %s (attempt %d)", path, attempt + 1)
                continue
            except httpx.TransportError as exc:
                last_problem = f"network error: {type(exc).__name__}"
                log.warning("PandaScore network error on %s: %s", path, type(exc).__name__)
                continue

            if response.status_code in _RETRY_STATUSES:
                last_problem = f"HTTP {response.status_code}"
                log.warning("PandaScore %s on %s (attempt %d)", response.status_code, path, attempt + 1)
                continue
            return _handle_response(response)

        raise UnavailableError(last_problem)


def _handle_response(response: httpx.Response) -> Any:
    status = response.status_code
    if status == 200:
        try:
            return response.json()
        except ValueError as exc:
            raise PandaScoreError("PandaScore sent a response that is not valid JSON.") from exc
    if status == 401:
        raise AuthError()
    if status == 403:
        raise PlanError()
    if status == 404:
        raise NotFoundError()
    if status == 429:
        raise RateLimitError(_retry_after(response))
    raise PandaScoreError(f"PandaScore returned an unexpected status (HTTP {status}).")


def _retry_after(response: httpx.Response) -> int | None:
    value = response.headers.get("Retry-After")
    try:
        return int(value) if value is not None else None
    except ValueError:
        return None


def _parse_list(model: type[M], data: Any) -> list[M]:
    if not isinstance(data, list):
        raise PandaScoreError("PandaScore sent data in an unexpected shape (expected a list).")
    items: list[M] = []
    for raw in data:
        try:
            items.append(model.model_validate(raw))
        except ValidationError as exc:
            item_id = raw.get("id") if isinstance(raw, dict) else None
            log.warning("Skipping %s id=%s that failed validation: %s", model.__name__, item_id, exc.error_count())
    return items
