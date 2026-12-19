"""Pydantic models for the parts of PandaScore's responses we use.

Unknown fields are ignored and most fields are optional, so small API changes
don't break the server.
"""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class _Base(BaseModel):
    model_config = ConfigDict(extra="ignore")


class Team(_Base):
    id: int
    name: str
    acronym: str | None = None
    location: str | None = None
    slug: str | None = None


class Opponent(_Base):
    type: str | None = None
    opponent: Team


class Result(_Base):
    team_id: int | None = None
    score: int = 0


class League(_Base):
    id: int | None = None
    name: str = ""


class Serie(_Base):
    id: int | None = None
    name: str | None = None
    full_name: str | None = None
    year: int | None = None


class TournamentRef(_Base):
    id: int
    name: str = ""
    tier: str | None = None


class Stream(_Base):
    raw_url: str | None = None
    language: str | None = None
    main: bool = False
    official: bool = False


class Match(_Base):
    id: int
    name: str = ""
    status: str | None = None  # not_started, running, finished, canceled, postponed
    begin_at: datetime | None = None
    scheduled_at: datetime | None = None
    end_at: datetime | None = None
    number_of_games: int | None = None
    match_type: str | None = None  # best_of, first_to, ...
    opponents: list[Opponent] = []
    results: list[Result] = []
    winner_id: int | None = None
    league: League | None = None
    serie: Serie | None = None
    tournament: TournamentRef | None = None
    streams_list: list[Stream] = []

    @property
    def start(self) -> datetime | None:
        return self.begin_at or self.scheduled_at


class Tournament(_Base):
    id: int
    name: str = ""
    begin_at: datetime | None = None
    end_at: datetime | None = None
    tier: str | None = None
    has_bracket: bool | None = None
    league: League | None = None
    serie: Serie | None = None


class Player(_Base):
    id: int
    name: str  # in-game name, e.g. "TenZ"
    first_name: str | None = None
    last_name: str | None = None
    nationality: str | None = None
    role: str | None = None
    active: bool | None = None
    current_team: Team | None = None

    @property
    def real_name(self) -> str | None:
        parts = [p for p in (self.first_name, self.last_name) if p]
        return " ".join(parts) or None


class Standing(_Base):
    rank: int | None = None
    team: Team | None = None
    # Group stages
    wins: int | None = None
    losses: int | None = None
    ties: int | None = None
    total: int | None = None
    game_wins: int | None = None
    game_losses: int | None = None
    # Brackets
    last_match: dict[str, Any] | None = None
