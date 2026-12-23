"""Connections: which outside services Ari can read for one project, and what it checked.

One shape for every provider so the console never has provider-specific guesses. A
connection is ``connected`` only after the provider itself confirmed the grant and the
chosen resource. Credentials never appear in any of these models.
"""

from enum import StrEnum

from pydantic import Field

from shared.base import ShortText, StrictModel, UtcDatetime


class ConnectionProvider(StrEnum):
    github = "github"
    supabase = "supabase"
    firebase = "firebase"
    railway = "railway"
    neon = "neon"


class ConnectionStatus(StrEnum):
    unavailable = "unavailable"  # this Ari server has no app registered with the provider
    not_connected = "not_connected"
    choosing = "choosing"  # signed in; the owner still has to pick one project
    connected = "connected"
    needs_reconnect = "needs_reconnect"  # provider revoked or expired the grant


class ConnectionCheckState(StrEnum):
    never = "never"
    running = "running"
    passed = "passed"  # everything in ``can_check`` was read and nothing was wrong
    problems = "problems"
    failed = "failed"  # could not finish; says nothing about safety


class ConnectionProblem(StrictModel):
    title: ShortText
    detail: str = Field(max_length=2000)
    severity: ShortText = Field(pattern="^(high|medium|low)$")
    fix: str | None = Field(default=None, max_length=2000)


class Connection(StrictModel):
    provider: ConnectionProvider
    status: ConnectionStatus
    resource_id: str | None = Field(default=None, max_length=200)
    resource_name: ShortText | None = None
    connected_at: UtcDatetime | None = None
    check_state: ConnectionCheckState = ConnectionCheckState.never
    last_checked_at: UtcDatetime | None = Field(
        default=None, description="Last check that finished. A newer failure never moves it."
    )
    last_error: str | None = Field(default=None, max_length=500)
    problems: list[ConnectionProblem] = Field(default_factory=list, max_length=200)
    can_check: list[ShortText] = Field(max_length=20)
    cannot_check: list[ShortText] = Field(max_length=20)
    can_manage: bool = Field(description="The caller is a project owner.")


class ConnectionList(StrictModel):
    items: list[Connection]


class ConnectionStart(StrictModel):
    authorize_url: str = Field(max_length=4000)


class ConnectionResource(StrictModel):
    id: str = Field(max_length=200)
    name: ShortText
    detail: ShortText | None = None


class ConnectionResourceList(StrictModel):
    items: list[ConnectionResource]


class ConnectionSelect(StrictModel):
    resource_id: str = Field(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9._:-]+$")
