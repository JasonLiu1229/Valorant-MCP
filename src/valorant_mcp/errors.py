"""Errors with messages that are safe and useful to show to Claude (and you).

Every message says what went wrong and what to do about it. None of them
contain the API token or raw response bodies.
"""


class PandaScoreError(Exception):
    """Base class: something went wrong talking to PandaScore."""


class MissingTokenError(PandaScoreError):
    def __init__(self) -> None:
        super().__init__(
            "PANDASCORE_TOKEN is not set. Create a free account at pandascore.co, "
            "copy your token, and put it in the .env file or the MCP client config."
        )


class AuthError(PandaScoreError):
    def __init__(self) -> None:
        super().__init__("PandaScore rejected the API token (HTTP 401). Check that PANDASCORE_TOKEN is correct.")


class PlanError(PandaScoreError):
    def __init__(self) -> None:
        super().__init__("This data is not included in your PandaScore plan (HTTP 403).")


class NotFoundError(PandaScoreError):
    def __init__(self, what: str = "resource") -> None:
        super().__init__(f"PandaScore could not find that {what} (HTTP 404).")


class RateLimitError(PandaScoreError):
    def __init__(self, retry_after_s: int | None = None) -> None:
        wait = f" Try again in about {retry_after_s} seconds." if retry_after_s else " Try again in a minute."
        super().__init__("PandaScore rate limit reached (HTTP 429)." + wait)


class UnavailableError(PandaScoreError):
    def __init__(self, detail: str) -> None:
        super().__init__(f"PandaScore is not reachable right now ({detail}). Try again shortly.")
