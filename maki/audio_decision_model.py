# OpenRouter's Decisions API accepts `input_audio` parts directly in `state`, but
# pydantic-ai's stock DecisionModel adapter only maps text and images, so audio
# must be transcribed by FileUnderstanding before routing. This subclass maps
# audio BinaryContent straight into OpenRouter's `state` array so Maki can make
# its routing decision from the raw audio without a separate transcription step.

from __future__ import annotations

from collections.abc import Iterator
from functools import cached_property

from pydantic import JsonValue
from pydantic_ai.exceptions import UserError
from pydantic_ai.messages import (
    BinaryContent,
    CachePoint,
    ImageUrl,
    ModelMessage,
    ModelRequest,
    TextContent,
    UserContent,
    UserPromptPart,
)
from pydantic_ai.models.openrouter_decisions import OpenRouterDecisionsModel
from pydantic_ai.profiles import ModelProfile, merge_profile


class AudioOpenRouterDecisionsModel(OpenRouterDecisionsModel):
    """OpenRouter decisions model that sends audio directly as `input_audio` state."""

    @cached_property
    def profile(self) -> ModelProfile:
        return merge_profile(
            super().profile, ModelProfile(supports_audio_file_input=True)
        )

    def _map_decision_input(
        self, messages: list[ModelMessage], *, turn: bool
    ) -> tuple[JsonValue, list[BinaryContent | ImageUrl]]:
        items = list(_iter_user_content(messages))
        if not any(isinstance(item, BinaryContent) and item.is_audio for item in items):
            return super()._map_decision_input(messages, turn=turn)

        state: list[JsonValue] = []
        for item in items:
            if isinstance(item, str):
                state.append(item)
            elif isinstance(item, TextContent):
                state.append(item.content)
            elif isinstance(item, CachePoint):
                continue
            elif isinstance(item, BinaryContent) and item.is_audio:
                state.append(
                    {
                        "type": "input_audio",
                        "input_audio": {
                            "data": item.base64,
                            "format": item.format,
                        },
                    }
                )
            else:
                raise UserError(
                    "This decision model supports text and audio input only."
                )
        return state, []


def _iter_user_content(messages: list[ModelMessage]) -> Iterator[UserContent]:
    for message in messages:
        if not isinstance(message, ModelRequest):
            continue
        for part in message.parts:
            if not isinstance(part, UserPromptPart):
                continue
            if isinstance(part.content, str):
                yield part.content
            else:
                yield from part.content
