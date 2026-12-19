# Valorant Esports MCP

An MCP server that lets Claude answer questions about the Valorant pro scene:
the next VCT event, when your team plays next, live matches, results and players.
Data comes from the [PandaScore](https://pandascore.co) API (free plan).

## What you can ask

| You ask | Tool Claude calls |
|---|---|
| "What's the nearest official VCT tournament?" | `find_nearest_tournament(scope="official_vct")` |
| "What's the nearest tournament?" | `find_nearest_tournament(scope="a_tier_and_above")` (S- and A-tier, VCT or not) |
| "When does Sentinels play next?" | `get_team_next_match` (date, opponent or **TBD**, tournament) |
| "How has Fnatic been doing?" | `get_team_recent_results` |
| "What's live right now?" | `get_live_matches` (score + stream link) |
| "What matches are on this week?" | `get_upcoming_matches` |
| "Which team is TenZ on?" | `get_player` (team name and acronym, role, nationality) |

Times are returned in UTC with an ISO timestamp; Claude converts them to your time zone.

## Setup

Requires [uv](https://docs.astral.sh/uv/) 0.14 or newer. The project runs on **Python 3.15.3**
(pinned in `.python-version`); uv downloads that Python for you on `uv sync`.
If uv says it can't find Python 3.15.3, update uv first (`scoop update uv`, or `uv self update`).

```bash
git clone <your-repo-url> valorant-mcp
cd valorant-mcp
uv sync
cp .env.example .env      # then paste your PandaScore token into .env
```

Get a free token by signing up at pandascore.co and copying it from your dashboard.
The free plan allows 1000 requests per hour; the built-in cache keeps usage far below that.

### Connect to Claude Code

```bash
claude mcp add valorant -- uv run --directory /absolute/path/to/valorant-mcp valorant-mcp
```

### Connect to Claude Desktop

Add this to `claude_desktop_config.json` (Settings → Developer → Edit Config), then restart Claude Desktop:

```json
{
  "mcpServers": {
    "valorant": {
      "command": "uv",
      "args": ["run", "--directory", "/absolute/path/to/valorant-mcp", "valorant-mcp"]
    }
  }
}
```

The server reads the token from `.env` in the project folder. You can also put it in the
config under `"env": {"PANDASCORE_TOKEN": "..."}`, but then keep that file private.

### Try it without Claude

The MCP Inspector lets you click through the tools in your browser (needs Node.js):

```bash
npx @modelcontextprotocol/inspector uv run valorant-mcp
```

## How it works

```
src/valorant_mcp/
├── server.py      # the 6 MCP tools, input checks, error handling
├── pandascore.py  # all HTTP: auth, retries, caching, request de-duplication
├── events.py      # domain logic: tiers, "official VCT", grouping stages into events
├── format.py      # turns data into short readable text for Claude
├── models.py      # pydantic models for PandaScore responses
├── cache.py       # in-memory TTL cache (LRU, size-capped)
├── errors.py      # readable error types
└── config.py      # settings from environment / .env
```

- **Official VCT** = the four franchised regional leagues (Kickoff, Stage 1, Stage 2),
  Masters and Champions. Challengers, Ascension and Game Changers are excluded. The rules
  are two regexes at the top of `events.py` if you want to change them.
- **Events vs stages:** PandaScore lists each stage ("Group Stage", "Playoffs") as its own
  tournament. The server groups them into one event, and merges the four regional
  Kickoffs into a single "VCT Kickoff" entry that lists the regions.
- **Nearest** = an event that is happening now, otherwise the next one to start.

### Caching

| Data | Kept for |
|---|---|
| Live matches | 30 s |
| Upcoming matches | 2 min |
| Past results | 5 min |
| Tournaments | 10 min |
| Team / player search | 1 h |

Identical requests that arrive at the same time share one API call.

### Errors

Every failure becomes a short message Claude can explain: missing or wrong token,
plan limits, rate limits (with wait time), PandaScore being down (after 2 retries with
backoff), unknown team or player (with "did you mean" suggestions), and invalid inputs.
Unexpected bugs are logged to stderr in full but shown to Claude only as a generic message.

## Security

- The token lives only in `.env` (ignored by git) or your MCP client config. It is stored as
  a `SecretStr`, sent only as an `Authorization` header, and never logged or returned.
- All tools are read-only and marked with MCP tool annotations (`readOnlyHint`,
  `destructiveHint=false`, `idempotentHint`, `openWorldHint`).
- Inputs are length-limited and stripped of control characters.
- Logs go to stderr, because stdout carries the MCP protocol.

## Tests

```bash
uv run pytest
```

The tests mock PandaScore (no token or network needed) and cover the API client
(auth, caching, retries, error mapping), the domain logic, and every tool end to end
through the MCP protocol.

## Limitations

- PandaScore's free plan has no live round-by-round data for Valorant; live scores are map counts.
- "Official VCT" is decided from league and series names. If PandaScore renames a league,
  adjust the regexes in `events.py`.
- Team and player search uses PandaScore's name search; very short queries may match the wrong team.
  The answer always shows which team was matched.
