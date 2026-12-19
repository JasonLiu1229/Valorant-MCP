"""Domain logic: official VCT detection, event grouping, nearest-event order, name matching."""

import pytest
from conftest import NOW, player, team, tournament

from valorant_mcp import events
from valorant_mcp.models import Player, Team, Tournament


@pytest.mark.parametrize(
    ("league", "serie", "expected"),
    [
        ("VCT Americas", "Kickoff 2027", True),
        ("VCT EMEA", "Stage 1 2027", True),
        ("Valorant Masters", "Santiago 2027", True),
        ("Valorant Champions", "2027", True),
        ("Challengers League", "North America 2027", False),
        ("VCT Challengers", "Split 1", False),
        ("Game Changers", "Championship 2026", False),
        ("Red Bull Home Ground", "2026", False),
    ],
)
def test_is_official_vct(league, serie, expected):
    assert events.is_official_vct(league, serie) is expected


def test_tiers():
    assert events.is_top_tier("s") and events.is_top_tier("A")
    assert not events.is_top_tier("b")
    assert not events.is_top_tier(None)


def _tournaments(raw):
    return [Tournament.model_validate(t) for t in raw]


def test_regional_kickoffs_merge_into_one_event():
    ts = _tournaments(
        [
            tournament(
                1, "Group Stage", "VCT Americas", "Kickoff 2027", "2027-01-15T18:00:00Z", "2027-02-01T00:00:00Z", "s"
            ),
            tournament(
                2, "Group Stage", "VCT EMEA", "Kickoff 2027", "2027-01-14T16:00:00Z", "2027-01-31T00:00:00Z", "s"
            ),
            tournament(
                3,
                "Playoffs",
                "VCT EMEA",
                "Kickoff 2027",
                "2027-01-24T16:00:00Z",
                "2027-02-02T00:00:00Z",
                "s",
                serie_id=20,
            ),
        ]
    )
    grouped = events.group_events(ts)
    assert len(grouped) == 1
    kickoff = grouped[0]
    assert kickoff.name == "VCT Kickoff 2027"
    assert kickoff.regions == ["Americas", "EMEA"]
    assert kickoff.begin.isoformat() == "2027-01-14T16:00:00+00:00"  # earliest region
    assert kickoff.end.isoformat() == "2027-02-02T00:00:00+00:00"  # latest stage
    assert kickoff.stages == ["Group Stage", "Playoffs"]


def test_nearest_events_scope_and_order():
    ts = _tournaments(
        [
            tournament(1, "Main", "VCT Americas", "Kickoff 2027", "2027-01-15T18:00:00Z", "2027-02-01T00:00:00Z", "s"),
            tournament(2, "Main", "Winter Invitational", "2026", "2026-12-28T15:00:00Z", "2027-01-03T00:00:00Z", "a"),
            tournament(3, "Main", "Small Cup", "December", "2026-12-20T15:00:00Z", "2026-12-21T00:00:00Z", "c"),
            tournament(
                4, "Final", "Ongoing Showmatch Series", "2026", "2026-12-18T15:00:00Z", "2026-12-22T00:00:00Z", "a"
            ),
            tournament(5, "Final", "Old Event", "2026", "2026-11-01T15:00:00Z", "2026-11-05T00:00:00Z", "s"),
        ]
    )
    grouped = events.group_events(ts)

    official = events.nearest_events(grouped, "official_vct", NOW)
    assert [e.name for e in official] == ["VCT Kickoff 2027"]

    top = events.nearest_events(grouped, "a_tier_and_above", NOW)
    # ongoing first, then upcoming by date; finished and tier-C events dropped
    assert [e.name for e in top] == ["Ongoing Showmatch Series 2026", "Winter Invitational 2026", "VCT Kickoff 2027"]

    everything = events.nearest_events(grouped, "any", NOW)
    assert [e.name for e in everything][:2] == ["Ongoing Showmatch Series 2026", "Small Cup December"]


def test_best_team_match_prefers_exact_then_acronym_then_prefix():
    teams = [
        Team.model_validate(t)
        for t in [team(2, "Sentinels Academy"), team(1, "Sentinels", "SEN"), team(3, "Fnatic", "FNC")]
    ]
    assert events.best_team_match("sentinels", teams)[0].id == 1
    assert events.best_team_match("SEN", teams)[0].id == 1
    assert events.best_team_match("fnc", teams)[0].id == 3
    assert events.best_team_match("fna", teams)[0].id == 3
    best, others = events.best_team_match("xyz", teams)
    assert best is None and others


def test_best_player_match_prefers_active_player_with_team():
    players = [
        Player.model_validate(player(1, "Boaster", None, active=False)),
        Player.model_validate(player(2, "Boaster", team(3, "Fnatic", "FNC"))),
    ]
    best, _ = events.best_player_match("boaster", players)
    assert best.id == 2
