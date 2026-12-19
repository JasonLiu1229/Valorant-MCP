"""Turn models into short, readable text for Claude.

Compact text beats raw JSON: it uses less context and Claude quotes it
accurately. Times are always UTC with an ISO stamp, so Claude can convert them
to the user's time zone.
"""

from datetime import datetime

from .events import Event, team_side
from .models import Match, Player

TBD = "TBD (to be decided)"


def fmt_time(dt: datetime | None, now: datetime) -> str:
    if dt is None:
        return "date not announced yet"
    stamp = dt.strftime("%a %d %b %Y, %H:%M UTC")
    return f"{stamp} ({_relative(dt, now)}) [{dt.isoformat()}]"


def fmt_date(dt: datetime | None) -> str:
    return dt.strftime("%d %b %Y") if dt else "TBA"


def match_format(m: Match) -> str | None:
    if not m.number_of_games:
        return None
    if m.match_type == "best_of":
        return f"Bo{m.number_of_games}"
    if m.match_type == "first_to":
        return f"first to {m.number_of_games}"
    return f"{m.number_of_games} games"


def event_label(m: Match) -> str:
    league = m.league.name if m.league else ""
    serie = (m.serie.full_name or m.serie.name or "") if m.serie else ""
    stage = m.tournament.name if m.tournament else ""
    head = serie if league and league.lower() in serie.lower() else " ".join(p for p in (league, serie) if p)
    return " · ".join(p for p in (head, stage) if p) or "Unknown tournament"


def teams_line(m: Match) -> str:
    names = [o.opponent.name for o in m.opponents]
    while len(names) < 2:
        names.append(TBD)
    return f"{names[0]} vs {names[1]}"


def score_line(m: Match) -> str | None:
    if not m.results or len(m.opponents) < 2:
        return None
    by_team = {r.team_id: r.score for r in m.results}
    a, b = (o.opponent for o in m.opponents[:2])
    return f"{a.name} {by_team.get(a.id, 0)}–{by_team.get(b.id, 0)} {b.name}"


def winner_name(m: Match) -> str | None:
    for o in m.opponents:
        if o.opponent.id == m.winner_id:
            return o.opponent.name
    return None


def main_stream(m: Match) -> str | None:
    streams = sorted(m.streams_list, key=lambda s: (not s.main, not s.official))
    return streams[0].raw_url if streams and streams[0].raw_url else None


def fmt_match(m: Match, now: datetime, *, show_score: bool = False, show_stream: bool = False) -> str:
    lines = [f"- {teams_line(m)}"]
    details = [fmt_time(m.start, now)]
    if fmt := match_format(m):
        details.append(fmt)
    lines.append(f"  When: {' · '.join(details)}")
    lines.append(f"  Tournament: {event_label(m)}")
    if m.status in ("postponed", "canceled"):
        lines.append(f"  Status: {m.status}")
    if show_score and (score := score_line(m)):
        win = winner_name(m)
        lines.append(f"  Score: {score}" + (f" (winner: {win})" if win else ""))
    if show_stream and (url := main_stream(m)):
        lines.append(f"  Watch: {url}")
    return "\n".join(lines)


def fmt_team_match(m: Match, team_id: int, now: datetime) -> str:
    me, opponent = team_side(m, team_id)
    details = [fmt_time(m.start, now)]
    if fmt := match_format(m):
        details.append(fmt)
    lines = [
        f"Opponent: {opponent.name if opponent else TBD}",
        f"When: {' · '.join(details)}",
        f"Tournament: {event_label(m)}",
    ]
    if m.status in ("postponed", "canceled"):
        lines.append(f"Status: {m.status}")
    return "\n".join(lines)


def fmt_result(m: Match, team_id: int, now: datetime) -> str:
    _, opponent = team_side(m, team_id)
    by_team = {r.team_id: r.score for r in m.results}
    mine = by_team.get(team_id, 0)
    theirs = by_team.get(opponent.id, 0) if opponent else 0
    outcome = "W" if m.winner_id == team_id else ("L" if m.winner_id else "–")
    when = m.end_at or m.start
    return (
        f"- {outcome} {mine}–{theirs} vs {opponent.name if opponent else 'unknown'}"
        f" · {fmt_date(when)} · {event_label(m)}"
    )


def fmt_event(e: Event, now: datetime) -> str:
    status = e.status(now)
    lines = [f"{e.name}"]
    if status == "ongoing":
        lines.append(f"  Status: ongoing (started {fmt_date(e.begin)}, ends {fmt_date(e.end)})")
    else:
        lines.append(f"  Starts: {fmt_time(e.begin, now)}")
        if e.end:
            lines.append(f"  Ends: {fmt_date(e.end)}")
    tags = [f"tier {e.tier.upper()}" if e.tier else "tier unknown"]
    if e.official_vct:
        tags.append("official VCT")
    lines.append(f"  Type: {', '.join(tags)}")
    if e.regions:
        lines.append(f"  Regions: {', '.join(e.regions)}")
    if e.stages:
        lines.append(f"  Stages: {', '.join(e.stages[:6])}" + (" …" if len(e.stages) > 6 else ""))
    return "\n".join(lines)


def fmt_player(p: Player) -> str:
    lines = [f"Player: {p.name}"]
    if p.real_name:
        lines.append(f"Real name: {p.real_name}")
    if p.current_team:
        team = p.current_team
        lines.append(f"Team: {team.name}" + (f" ({team.acronym})" if team.acronym else ""))
    else:
        lines.append("Team: no current team (free agent, inactive or retired)")
    if p.role:
        lines.append(f"Role: {p.role}")
    if p.nationality:
        lines.append(f"Nationality: {p.nationality}")
    if p.active is False:
        lines.append("Status: inactive")
    return "\n".join(lines)


def _relative(dt: datetime, now: datetime) -> str:
    seconds = (dt - now).total_seconds()
    future = seconds >= 0
    seconds = abs(seconds)
    if seconds < 3600:
        amount = f"{max(1, round(seconds / 60))} min"
    elif seconds < 86400 * 2:
        amount = f"{round(seconds / 3600)} h"
    else:
        amount = f"{round(seconds / 86400)} days"
    return f"in {amount}" if future else f"{amount} ago"
