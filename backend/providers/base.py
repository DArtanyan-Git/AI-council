"""Common contract of every council member's backend: one request in, a stream of StreamEvent out (SPEC §4.3)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from typing import Any, AsyncIterator, Callable, ClassVar, Literal, TYPE_CHECKING

if TYPE_CHECKING:
    from .local_tools import ToolBox

Billing = Literal["subscription", "api_payg", "free", "local"]
Status = Literal[
    "thinking", "reading_file", "searching_web", "running_tool", "searching_memory", "drafting", "paused_quota", "waiting_app"
]


@dataclass(frozen=True)
class Capabilities:
    """What a member on this provider and model can do (SPEC §4.1)."""

    supports_streaming: bool
    supports_vision: bool
    supports_tools: bool
    supports_native_files: bool  # False: the council itself has to hand over files and the internet, see local_tools.py
    supports_prompt_cache: bool
    supports_reasoning_effort: bool
    billing_type: Billing
    shared_quota_group: str


@dataclass(frozen=True)
class Usage:
    """Tokens of ONE turn. input_tokens never includes the cached part, whatever the source counts."""

    input_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = None
    is_estimated: bool = False
    billing: Billing = "subscription"

    def __add__(self, other: Usage) -> Usage:
        costs = [c for c in (self.cost_usd, other.cost_usd) if c is not None]
        return Usage(
            self.input_tokens + other.input_tokens,
            self.cache_read_tokens + other.cache_read_tokens,
            self.cache_write_tokens + other.cache_write_tokens,
            self.output_tokens + other.output_tokens,
            sum(costs) if costs else None,
            self.is_estimated or other.is_estimated,
            other.billing,
        )

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Quota:
    """One limit window of a subscription, exactly as the CLI reported it."""

    window: str
    label: str
    used_pct: float
    reset_at: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ToolUse:
    name: str
    status: Status = "running_tool"
    detail: str = ""
    ok: bool = True
    url: str = ""  # the page that was opened, for the list of sources


@dataclass(frozen=True)
class CouncilTools:
    """The only MCP server a CLI gets in a turn: the connections of the user through the council. See integrations/turns.py."""

    folder: str  # holds .agents/mcp_config.json
    command: str
    args: list[str]
    busy: Callable[[], bool]  # a call is going on, perhaps waiting for the user
    server: ClassVar[str] = "council"
    timeout: ClassVar[int] = 20 * 60  # seconds for one call: the user has 15 minutes to answer a card


@dataclass
class TurnRequest:
    prompt: str
    project_dir: str = ""
    model: str = ""
    effort: str = ""
    session_id: str = ""
    access_mode: str = "readonly"
    yolo: bool = False  # SPEC §7.2: Unrestricted/YOLO mode off by default; opt-in only
    extra_dirs: list[str] = field(default_factory=list)
    image_paths: list[str] = field(default_factory=list)
    # What the previous turn of this session left in TurnResult.session_totals.
    session_totals: dict[str, Any] = field(default_factory=dict)
    web: bool = True  # may the member use the internet
    council: CouncilTools | None = None  # only for a CLI
    acts: bool = False  # the tools of the council act on the computer; the files of the project stay read-only
    # Only for providers without a native session: the rules, the tools and the conversation so far.
    system: list[str] = field(default_factory=list)
    toolbox: ToolBox | None = None
    history: dict[str, Any] = field(default_factory=dict)
    cache_key: str = ""


@dataclass
class TurnResult:
    agent_id: str
    content: str
    is_error: bool = False
    needs_auth: bool = False
    quota_exceeded: bool = False
    empty_response: bool = False
    crashed: bool = False  # the program itself fell, whatever it was asked
    denied_actions: list[str] = field(default_factory=list)
    is_pass: bool = False
    pass_note: str = ""
    session_id: str = ""
    session_totals: dict[str, Any] = field(default_factory=dict)
    history: dict[str, Any] = field(default_factory=dict)
    session_broken: bool = True  # after an error: is it worth trying once more in a new session
    resumed: bool = False
    duration_ms: int = 0
    model_used: str = ""
    effort_used: str = ""
    usage: Usage | None = None
    tools: list[ToolUse] = field(default_factory=list)


@dataclass
class StreamEvent:
    """`done` and `error` are terminal: exactly one of them ends every stream and carries `result`."""

    type: Literal["status", "text_delta", "tool_call", "tool_result", "usage", "quota_update", "done", "error"]
    status: Status | None = None
    detail: str = ""
    text: str = ""
    tool: ToolUse | None = None
    usage: Usage | None = None
    quotas: list[Quota] = field(default_factory=list)
    result: TurnResult | None = None


class BaseProvider(ABC):
    id: str
    name: str
    subtitle: str
    color: str
    quota_group: str
    static_models: list[dict[str, str]]
    efforts: list[dict[str, str]]

    @abstractmethod
    def available(self) -> bool: ...

    @abstractmethod
    def stream(self, req: TurnRequest) -> AsyncIterator[StreamEvent]: ...

    @abstractmethod
    def capabilities(self, model: str = "") -> Capabilities: ...

    def quick(self, model: str, effort: str) -> tuple[str, str]:
        """What answers soonest here, for a spoken conversation: a light model unless the user has chosen one, and the
        shortest reasoning."""
        return model, effort

    async def list_models(self) -> list[dict[str, str]]:
        """Models offered right now. Falls back to the static list when the source cannot tell."""
        return self.static_models

    async def read_quotas(self) -> list[Quota]:
        """Ask for the limits without spending a turn. Empty when the source reports them only during a turn."""
        return []


AUTH_MARKERS = (
    "authentication required", "failed to authenticate", "oauth session expired", "please visit the url to log in",
    "not logged in", "please run `claude login`", "login required",
)
QUOTA_MARKERS = (
    "usage limit", "rate limit", "rate_limit", "quota exceeded", "insufficient_quota", "purchase more credits",
    "too many requests", "http 429", "status 429", "error 429", "credit balance is too low", "overloaded_error",
)


def is_auth_error(text: str) -> bool:
    low = text.lower()
    return any(m in low for m in AUTH_MARKERS)


def is_quota_error(text: str) -> bool:
    """Only for text that is already known to be an error, never for a normal answer."""
    low = text.lower()
    return any(m in low for m in QUOTA_MARKERS)


def window_label(minutes: int) -> str:
    return f"{minutes // 1440} дн" if minutes >= 1440 else f"{minutes // 60} ч"
