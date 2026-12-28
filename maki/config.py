import os
from typing import Annotated, Any, Self
from urllib.parse import urlsplit

import aiohttp
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic.alias_generators import to_camel
from pydantic_ai.settings import ThinkingEffort


class MakiConfig(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    twitch_client_id: str
    twitch_client_secret: str
    broadcaster_name: str
    openrouter_api_key: Annotated[str, StringConstraints(strip_whitespace=True)]
    decision_model: str = "google/gemini-decision-2"
    low_effort_model: str = "google/gemini-3.1-flash-lite"
    medium_effort_model: str = "google/gemini-3.5-flash-lite"
    high_effort_model: str = "google/gemini-helium"
    max_tokens: int = Field(ge=1)
    reasoning_effort: ThinkingEffort = "medium"
    communication_bus_url: str
    screenshot_monitor: str = "HDMI-A-1"
    text_speed: int = 30
    title_prefix: str = ""
    ignored_users: list[str] = Field(default_factory=list)
    consider_all_messages: bool = False
    important_context: str = ""
    mcp_servers: list[str] = Field(default_factory=list)
    autonomous_mean_s: int = Field(default=900, ge=1)
    autonomous_sd_s: int = Field(default=300, ge=0)
    autonomous_min_s: int = Field(default=1, ge=1)
    autonomous_max_s: int = Field(default=1800, ge=1)

    @field_validator(
        "decision_model",
        "low_effort_model",
        "medium_effort_model",
        "high_effort_model",
    )
    @classmethod
    def _strip_or_default_model(cls, value: str, info: ValidationInfo) -> str:
        stripped = value.strip()
        if not stripped and info.field_name is not None:
            default = cls.model_fields[info.field_name].default
            assert isinstance(default, str)
            return default
        provider, sep, model = stripped.partition("/")
        if not sep or not provider or not model:
            raise ValueError(
                f"Model ID {stripped!r} must be in 'provider/model' format"
            )
        return stripped

    @field_validator("mcp_servers")
    @classmethod
    def _clean_mcp_servers(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for raw in value:
            entry = raw.strip()
            if not entry:
                continue
            parsed = urlsplit(entry)
            if parsed.scheme not in ("http", "https") or not parsed.hostname:
                raise ValueError(
                    f"MCP server URL {entry!r} must be an http:// or https:// URL with a host"
                )
            if any(char.isspace() for char in entry):
                raise ValueError(
                    f"MCP server URL {entry!r} must not contain whitespace"
                )
            try:
                parsed.port
            except ValueError as exc:
                raise ValueError(
                    f"MCP server URL {entry!r} has an invalid port"
                ) from exc
            cleaned.append(entry)
        return cleaned

    @model_validator(mode="after")
    def _validate_autonomous_bounds(self) -> Self:
        if self.autonomous_min_s > self.autonomous_max_s:
            raise ValueError(
                f"autonomous_min_s ({self.autonomous_min_s}) must be <= "
                f"autonomous_max_s ({self.autonomous_max_s})"
            )
        return self


class BotToken(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    access_token: str
    refresh_token: str | None = None
    scope: list[str] | None = None
    expires_in: int | None = None
    obtainment_timestamp: int | None = None


def captain_base_url() -> str:
    env = os.getenv("CAPTAIN_BASE_URL", "http://localhost:4173")
    return env.rstrip("/")


async def fetch_maki_config() -> MakiConfig:
    base = captain_base_url()
    url = f"{base}/api/config"
    print(f"[CONFIG] Fetching config from {url}")
    async with aiohttp.ClientSession() as session:
        async with session.get(url) as resp:
            resp.raise_for_status()
            data = await resp.json()
    maki_cfg = data.get("makiConfig")
    if not maki_cfg:
        raise RuntimeError(
            f"Captain at {url} returned no makiConfig. "
            "Populate makiConfig in captain/config.yml."
        )
    print(
        f"[CONFIG] Obtained config: decision={maki_cfg.get('decisionModel')}, "
        f"low={maki_cfg.get('lowEffortModel')}, medium={maki_cfg.get('mediumEffortModel')}, "
        f"high={maki_cfg.get('highEffortModel')}, broadcaster={maki_cfg.get('broadcasterName')}"
    )
    parsed = MakiConfig(**maki_cfg, ignored_users=data.get("ignoredUsers") or [])
    print(f"[CONFIG] Parsed config successfully")
    return parsed


async def fetch_bot_token() -> BotToken:
    base = captain_base_url()
    url = f"{base}/api/twitch/bot-token"
    print(f"[CONFIG] Fetching bot token from {url}")
    async with aiohttp.ClientSession() as session:
        async with session.get(url) as resp:
            if resp.status == 404:
                raise RuntimeError(
                    f"Captain at {url} returned no bot token. "
                    "Run `bun run authflow.ts bot` in the captain directory first."
                )
            resp.raise_for_status()
            data = await resp.json()
    bot_token = BotToken(**data)
    print(f"[CONFIG] Obtained bot token: scopes={bot_token.scope}")
    return bot_token


if __name__ == "__main__":
    base: dict[str, Any] = dict(
        twitch_client_id="id",
        twitch_client_secret="secret",
        broadcaster_name="streamer",
        openrouter_api_key="key",
        communication_bus_url="ws://localhost:3001/senders",
        max_tokens=1024,
    )
    valid = MakiConfig(
        **base,
        mcp_servers=[" ", " http://localhost:8000/mcp ", "https://x/mcp"],
    )
    assert valid.mcp_servers == ["http://localhost:8000/mcp", "https://x/mcp"]
    for bad in (
        "ftp://x/mcp",
        "http:///mcp",
        "notaurl",
        "http://exa mple/mcp",
        "http://x:notaport/mcp",
        "http://localhost:99999/mcp",
    ):
        try:
            MakiConfig(**base, mcp_servers=[bad])
        except ValidationError:
            pass
        else:
            raise AssertionError(f"expected ValidationError for {bad!r}")
    try:
        MakiConfig(**base, autonomous_min_s=10, autonomous_max_s=5)
    except ValidationError:
        pass
    else:
        raise AssertionError("expected ValidationError for inverted bounds")
    equal_bounds = MakiConfig(**base, autonomous_min_s=5, autonomous_max_s=5)
    assert equal_bounds.autonomous_min_s == equal_bounds.autonomous_max_s == 5
    print("config self-check passed")
