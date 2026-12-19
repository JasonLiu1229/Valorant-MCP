"""Domain logic: tiers, what counts as official VCT, grouping and picking.

PandaScore models esports as League > Serie > Tournament > Match. A
"tournament" there is one stage ("Group A", "Playoffs"). People think in
events ("VCT Kickoff 2027"), so stages are grouped into events here.
"""

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal

from .models import Match, Player, Team, Tournament

Scope = Literal["official_vct", "a_tier_and_above", "any"]

TIER_ORDER = {"s": 0, "a": 1, "b": 2, "c": 3, "d": 4}
TOP_TIERS = ["s", "a"]

# Official VCT = Riot's top circuit: the four franchised regional leagues
# (Kickoff, Stage 1, Stage 2), Masters and Champions. The tier-2 parts of the
# ecosystem (Challengers, Ascension, Game Changers) are left out on purpose.
_OFFICIAL_INCLUDE = re.compile(
    r"\bVCT\b|champions tour|\bvalorant (champions|masters)\b|^masters\b|^champions\b",
    re.IGNORECASE,
)
_OFFICIAL_EXCLUDE = re.compile(r"challengers|ascension|game changers|academy|premier|qualifier", re.IGNORECASE)
# Regional leagues whose series run in parallel (e.g. Kickoff in all four regions).
_VCT_REGIONAL_LEAGUE = re.compile(r"^VCT (Americas|EMEA|Pacific|China)$", re.IGNORECASE)


def utcnow() -> datetime:
    """Current time. Tests replace this to freeze the clock."""
    return datetime.now(UTC)


def tier_rank(tier: str | None) -> int:
    return TIER_ORDER.get((tier or "").lower(), 99)


def is_top_tier(tier: str | None) -> bool:
    return tier_rank(tier) <= TIER_ORDER["a"]


def is_official_vct(league_name: str | None, serie_name: str | None = None) -> bool:
    text = f"{league_name or ''} {serie_name or ''}".strip()
    return bool(_OFFICIAL_INCLUDE.search(text)) and not _OFFICIAL_EXCLUDE.search(text)


# --------------------------------------------------------------------- events


@dataclass
class Event:
    name: str
    begin: datetime | None
    end: datetime | None
    tier: str | None
    official_vct: bool
    regions: list[str] = field(default_factory=list)
    stages: list[str] = field(default_factory=list)

    def status(self, now: datetime) -> Literal["ongoing", "upcoming", "finished"]:
        if self.end is not None and self.end < now:
            return "finished"
        if self.begin is not None and self.begin <= now:
            return "ongoing"
        return "upcoming"


def group_events(tournaments: list[Tournament]) -> list[Event]:
    """Merge tournament stages into events. Parallel VCT regional series with
    the same name (e.g. "Kickoff 2027" in Americas, EMEA, Pacific, China) become
    one event that lists its regions."""
    events: dict[tuple[str, ...], Event] = {}
    for t in tournaments:
        league = t.league.name if t.league else ""
        serie = (t.serie.full_name or t.serie.name or "") if t.serie else ""
        official = is_official_vct(league, serie)
        regional = bool(_VCT_REGIONAL_LEAGUE.match(league))

        if official and regional and serie:
            key: tuple[str, ...] = ("vct-regional", serie.lower())
            name = serie if serie.upper().startswith("VCT") else f"VCT {serie}"
            region = league[4:]  # "VCT Americas" -> "Americas"
        else:
            key = ("serie", str(t.serie.id) if t.serie and t.serie.id else f"t{t.id}")
            name = _join_label(league, serie) or t.name
            region = None

        event = events.get(key)
        if event is None:
            event = Event(name=name, begin=t.begin_at, end=t.end_at, tier=t.tier, official_vct=official)
            events[key] = event
        else:
            event.begin = _min_dt(event.begin, t.begin_at)
            event.end = _max_dt(event.end, t.end_at)
            if tier_rank(t.tier) < tier_rank(event.tier):
                event.tier = t.tier
        if region and region not in event.regions:
            event.regions.append(region)
        if t.name and t.name not in event.stages:
            event.stages.append(t.name)
    return list(events.values())


def nearest_events(events: list[Event], scope: Scope, now: datetime) -> list[Event]:
    """Events matching the scope, nearest first: ongoing events (by start date),
    then upcoming events (by start date). Finished events are dropped."""
    if scope == "official_vct":
        events = [e for e in events if e.official_vct]
    elif scope == "a_tier_and_above":
        events = [e for e in events if is_top_tier(e.tier)]

    far_future = datetime.max.replace(tzinfo=UTC)
    ongoing = sorted((e for e in events if e.status(now) == "ongoing"), key=lambda e: e.begin or far_future)
    upcoming = sorted((e for e in events if e.status(now) == "upcoming"), key=lambda e: e.begin or far_future)
    return ongoing + upcoming


# --------------------------------------------------------------- name matching


def best_team_match(query: str, teams: list[Team]) -> tuple[Team | None, list[Team]]:
    """Pick the team the user most likely meant. Returns (best, other_candidates)."""
    return _best_by_name(query, teams, lambda t: [t.name, t.acronym])


def best_player_match(query: str, players: list[Player]) -> tuple[Player | None, list[Player]]:
    # Prefer active players with a team when names tie.
    ranked = sorted(players, key=lambda p: (p.active is False, p.current_team is None))
    return _best_by_name(query, ranked, lambda p: [p.name])


def _best_by_name(query, items, names_of):
    q = _norm(query)
    if not items:
        return None, []

    def score(item) -> tuple[int, int]:
        names = [_norm(n) for n in names_of(item) if n]
        if q in names:
            return (0, 0)  # exact name or acronym
        if any(n.startswith(q) for n in names):
            return (1, min(len(n) for n in names))
        if any(q in n for n in names):
            return (2, min(len(n) for n in names))
        return (3, 0)

    ranked = sorted(items, key=score)  # stable: keeps API order on ties
    best = ranked[0]
    if score(best)[0] == 3:
        return None, ranked[:5]
    return best, ranked[1:5]


def team_side(match: Match, team_id: int) -> tuple[Team | None, Team | None]:
    """(this team, opponent) for a match. Opponent is None when still TBD."""
    me = opponent = None
    for o in match.opponents:
        if o.opponent.id == team_id:
            me = o.opponent
        else:
            opponent = o.opponent
    return me, opponent


# -------------------------------------------------------------------- helpers


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _join_label(league: str, serie: str) -> str:
    if not serie:
        return league
    if league and league.lower() in serie.lower():
        return serie
    return f"{league} {serie}".strip()


def _min_dt(a: datetime | None, b: datetime | None) -> datetime | None:
    return min((d for d in (a, b) if d), default=None)


def _max_dt(a: datetime | None, b: datetime | None) -> datetime | None:
    return max((d for d in (a, b) if d), default=None)
