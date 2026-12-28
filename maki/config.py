import os
from typing import Annotated

import aiohttp
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationInfo,
    field_validator,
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
