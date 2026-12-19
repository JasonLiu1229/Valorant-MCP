"""The MCP server: six read-only tools for Valorant esports.

Claude picks a tool from its name and docstring, so the docstrings below say
exactly which questions each tool answers.
"""

import asyncio
import functools
import logging
import re
import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Annotated, ParamSpec

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from . import events
from .config import get_settings
from .errors import MissingTokenError, PandaScoreError
from .events import TOP_TIERS, Scope
from .format import TBD, fmt_event, fmt_match, fmt_player, fmt_result, fmt_team_match
from .models import Team
from .pandascore import PandaScoreClient

log = logging.getLogger("valorant_mcp")

INSTRUCTIONS = """\
Valorant esports data (pro matches, tournaments, teams, players) from PandaScore.
- "nearest/next VCT or official tournament" -> find_nearest_tournament(scope="official_vct")
- "nearest/next tournament" (no VCT mentioned) -> find_nearest_tournament(scope="a_tier_and_above")
- "when does <team> play next" -> get_team_next_match
- "how did <team> do / recent results" -> get_team_recent_results
- "what's live / on right now" -> get_live_matches
- "what matches are this week / schedule" -> get_upcoming_matches
- "which team is <player> on / who is <player>" -> get_player
All times are UTC. Convert them to the user's time zone when you know it.
An opponent shown as TBD has not been decided yet."""

# --------------------------------------------------------------------- client


class _State:
    client: PandaScoreClient | None = None


def get_client() -> PandaScoreClient:
    """Create the API client on first use, so the server still starts (and can
    explain the problem) when the token is missing."""
    if _State.client is None:
        settings = get_settings()
        token = settings.pandascore_token.get_secret_value().strip()
        if not token:
            raise MissingTokenError()
        _State.client = PandaScoreClient(
            token=token,
            base_url=settings.pandascore_base_url,
            timeout_s=settings.http_timeout_s,
            max_retries=settings.max_retries,
        )
    return _State.client


def set_client(client: PandaScoreClient | None) -> None:
    """Swap the client (used by tests)."""
    _State.client = client


@asynccontextmanager
async def lifespan(_server: MCPServer) -> AsyncIterator[None]:
    try:
        yield
    finally:
        if _State.client is not None:
            await _State.client.aclose()
            _State.client = None


mcp = MCPServer(name="valorant-esports", instructions=INSTRUCTIONS, version="0.1.0", lifespan=lifespan)

READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True)

# ------------------------------------------------------------- error handling

P = ParamSpec("P")


def tool_errors(fn: Callable[P, Awaitable[str]]) -> Callable[P, Awaitable[str]]:
    """Turn our errors into clean tool errors Claude can explain. Anything
    unexpected is logged in full (to stderr) but shown as a short message."""

    @functools.wraps(fn)
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> str:
        try:
            return await fn(*args, **kwargs)
        except ToolError:
            raise
        except PandaScoreError as exc:
            raise ToolError(str(exc)) from exc
        except Exception as exc:
            log.exception("Unexpected error in tool %s", fn.__name__)
            raise ToolError("Unexpected internal error in the Valorant server. Details are in its log.") from exc

    return wrapper


_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


def clean_name(text: str, what: str) -> str:
    cleaned = " ".join(_CONTROL_CHARS.sub("", text).split())
    if not cleaned:
        raise ToolError(f"Please give a {what} name.")
    return cleaned


TeamName = Annotated[
    str, Field(min_length=1, max_length=50, description="Team name or acronym, e.g. 'Sentinels', 'FNC', 'Paper Rex'")
]

# ---------------------------------------------------------------------- tools


@mcp.tool(annotations=READ_ONLY)
@tool_errors
async def find_nearest_tournament(
    scope: Annotated[
        Scope,
        Field(
            description=(
                "'official_vct' = only Riot's official VCT events (Kickoff, Stages, Masters, Champions). "
                "'a_tier_and_above' = any S- or A-tier event, VCT or not. "
                "'any' = every tier, including small events."
            )
        ),
    ] = "a_tier_and_above",
    count: Annotated[int, Field(ge=1, le=10, description="How many events to list, nearest first")] = 3,
) -> str:
    """Find the nearest Valorant tournament: one that is happening now, or else the next to start.

    Use scope="official_vct" when the user asks about VCT or official events
    ("what is the nearest official VCT tournament?"). Use scope="a_tier_and_above"
    when they just ask for the nearest or next tournament.
    """
    client = get_client()
    tiers = {"official_vct": ["s", "a", "b"], "a_tier_and_above": TOP_TIERS, "any": None}[scope]
    running, upcoming = await asyncio.gather(
        client.tournaments("running", tiers=tiers),
        client.tournaments("upcoming", tiers=tiers),
    )
    now = events.utcnow()
    found = events.nearest_events(events.group_events(running + upcoming), scope, now)
    label = {"official_vct": "official VCT ", "a_tier_and_above": "S/A-tier ", "any": ""}[scope]
    if not found:
        return (
            f"No ongoing or upcoming {label}Valorant tournaments are listed on PandaScore right now. "
            "Schedules are usually published a few weeks before an event."
        )

    blocks = [f"Nearest {label}Valorant tournament:\n{fmt_event(found[0], now)}"]
    if len(found) > 1 and count > 1:
        rest = "\n".join(fmt_event(e, now) for e in found[1:count])
        blocks.append(f"After that:\n{rest}")
    return "\n\n".join(blocks)


@mcp.tool(annotations=READ_ONLY)
@tool_errors
async def get_team_next_match(team: TeamName) -> str:
    """Next match for a specific team: date and time, opponent (or TBD if not
    decided yet) and the tournament. Also says if the team is playing live right now."""
    client = get_client()
    found, note = await _resolve_team(client, clean_name(team, "team"))
    running, upcoming = await asyncio.gather(
        client.matches("running", team_id=found.id, per_page=5),
        client.matches("upcoming", team_id=found.id, per_page=10),
    )
    now = events.utcnow()
    parts = [f"Team: {found.name}" + (f" ({found.acronym})" if found.acronym else "") + note]

    for m in running:
        parts.append("LIVE NOW:\n" + fmt_match(m, now, show_score=True, show_stream=True))

    playable = [m for m in upcoming if m.status != "canceled"]
    playable.sort(key=lambda m: (m.start is None, m.start or now))
    if playable:
        parts.append("Next match:\n" + fmt_team_match(playable[0], found.id, now))
        later = [fmt_match(m, now) for m in playable[1:3]]
        if later:
            parts.append("Also coming up:\n" + "\n".join(later))
    elif not running:
        parts.append(
            "No upcoming match is scheduled for this team on PandaScore yet. "
            f"Their next opponent is {TBD} until the schedule is published."
        )
    return "\n\n".join(parts)


@mcp.tool(annotations=READ_ONLY)
@tool_errors
async def get_team_recent_results(
    team: TeamName,
    limit: Annotated[int, Field(ge=1, le=20, description="How many past matches to show")] = 5,
) -> str:
    """Recent results for a team: wins and losses with scores, opponents and tournaments."""
    client = get_client()
    found, note = await _resolve_team(client, clean_name(team, "team"))
    past = await client.matches("past", team_id=found.id, per_page=limit)
    now = events.utcnow()
    finished = [m for m in past if m.status == "finished"][:limit]
    if not finished:
        return f"Team: {found.name}{note}\nNo finished matches found on PandaScore."
    wins = sum(1 for m in finished if m.winner_id == found.id)
    lines = [f"Team: {found.name}{note}", f"Last {len(finished)} matches: {wins}W–{len(finished) - wins}L"]
    lines += [fmt_result(m, found.id, now) for m in finished]
    return "\n".join(lines)


@mcp.tool(annotations=READ_ONLY)
@tool_errors
async def get_live_matches(
    top_tier_only: Annotated[bool, Field(description="Only S- and A-tier tournaments")] = False,
) -> str:
    """Valorant pro matches being played right now, with current score and stream link."""
    client = get_client()
    matches = await client.matches("running", per_page=50)
    if top_tier_only:
        matches = [m for m in matches if events.is_top_tier(m.tournament.tier if m.tournament else None)]
    if not matches:
        return "No Valorant pro matches are live right now."
    now = events.utcnow()
    return "Live now:\n" + "\n".join(fmt_match(m, now, show_score=True, show_stream=True) for m in matches)


@mcp.tool(annotations=READ_ONLY)
@tool_errors
async def get_upcoming_matches(
    days: Annotated[int, Field(ge=1, le=30, description="How many days ahead to look")] = 7,
    top_tier_only: Annotated[bool, Field(description="Only S- and A-tier tournaments")] = True,
    limit: Annotated[int, Field(ge=1, le=30, description="Maximum matches to list")] = 15,
) -> str:
    """Schedule of upcoming Valorant pro matches across all teams for the next few days."""
    client = get_client()
    now = events.utcnow()
    horizon = now + timedelta(days=days)
    matches = await client.matches("upcoming", per_page=100)
    selected = [
        m
        for m in matches
        if m.start is not None
        and m.start <= horizon
        and m.status != "canceled"
        and (not top_tier_only or events.is_top_tier(m.tournament.tier if m.tournament else None))
    ]
    selected.sort(key=lambda m: m.start)
    if not selected:
        scope = "S/A-tier " if top_tier_only else ""
        return f"No {scope}Valorant matches are scheduled in the next {days} days."
    shown = selected[:limit]
    more = f"\n(+{len(selected) - len(shown)} more)" if len(selected) > len(shown) else ""
    return f"Upcoming matches (next {days} days):\n" + "\n".join(fmt_match(m, now) for m in shown) + more


@mcp.tool(annotations=READ_ONLY)
@tool_errors
async def get_player(
    name: Annotated[str, Field(min_length=1, max_length=50, description="Player's in-game name, e.g. 'TenZ', 'aspas'")],
) -> str:
    """Look up a pro Valorant player: which team they play for (name and acronym), role and nationality."""
    client = get_client()
    query = clean_name(name, "player")
    players = await client.search_players(query)
    best, others = events.best_player_match(query, players)
    if best is None:
        hint = f" Did you mean: {', '.join(p.name for p in others)}?" if others else ""
        return f"No Valorant pro player named '{query}' found on PandaScore.{hint}"
    text = fmt_player(best)
    if others:
        text += f"\n(Other players with similar names: {', '.join(p.name for p in others[:3])})"
    return text


# -------------------------------------------------------------------- helpers


async def _resolve_team(client: PandaScoreClient, query: str) -> tuple[Team, str]:
    teams = await client.search_teams(query)
    best, others = events.best_team_match(query, teams)
    if best is None:
        hint = f" Did you mean: {', '.join(t.name for t in others)}?" if others else ""
        raise ToolError(f"No Valorant team named '{query}' found on PandaScore.{hint}")
    exact = query.lower() in {best.name.lower(), (best.acronym or "").lower()}
    note = "" if exact else f"  [matched from '{query}']"
    return best, note


def main() -> None:
    settings = get_settings()
    # stdout is the MCP channel in stdio mode, so all logging goes to stderr.
    logging.basicConfig(
        stream=sys.stderr, level=settings.log_level.upper(), format="%(levelname)s %(name)s: %(message)s"
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    mcp.run("stdio")


if __name__ == "__main__":
    main()
