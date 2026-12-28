import asyncio
import re

from pydantic_ai import ModelRetry, Tool

from prompts import CHAT_KEYWORD_ADDENDUM, chat_messages_block, encode_chat_field
from triggers.base import Priority, Trigger, TriggerContext

IGNORE_S = 30.0
_MAX_KEYWORDS = 50
_MAX_KEYWORD_CHARS = 100


def _keyword_pattern(key: str) -> re.Pattern[str]:
    escaped = r"\s+".join(re.escape(part) for part in key.split())
    return re.compile(rf"(?<!\w){escaped}(?!\w)")


class ChatKeywordTrigger(Trigger):
    name = "ChatKeyword"
    priority = Priority.CHAT_KEYWORD

    def __init__(self) -> None:
        self._keywords: dict[str, tuple[str, re.Pattern[str]]] = {}
        self._pending: asyncio.Future[tuple[str, str, str]] | None = None

    def _format_keywords(self) -> str:
        return (
            ", ".join(repr(label) for label, _ in self._keywords.values()) or "(none)"
        )

    async def add_chat_keyword(self, keyword: str) -> str:
        """General Tool: Add a keyword to the chat keyword activation trigger.

        Whenever a Twitch chatter sends a message containing an active keyword
        (case-insensitive), you will be activated to react (subject to at least
        a 30-second ignore window after priming).

        Args:
            keyword: A word or short phrase to watch for in Twitch chat (max 100 characters).

        Returns:
            str: Confirmation and the current list of active keywords.
        """
        cleaned = " ".join(keyword.split())
        if not cleaned:
            raise ModelRetry("keyword cannot be empty")
        if len(cleaned) > _MAX_KEYWORD_CHARS:
            raise ModelRetry(f"keyword exceeds {_MAX_KEYWORD_CHARS} characters")
        key = cleaned.casefold()
        if key in self._keywords:
            existing = self._keywords[key][0]
            return f"Keyword {existing!r} is already active. Active keywords: {self._format_keywords()}"
        if len(self._keywords) >= _MAX_KEYWORDS:
            raise ModelRetry(
                f"Maximum of {_MAX_KEYWORDS} keywords reached; remove one first."
            )
        self._keywords[key] = (cleaned, _keyword_pattern(key))
        print(f"[CHAT-KEYWORD] Added keyword: {cleaned!r}")
        return f"Added chat activation keyword {cleaned!r}. Active keywords: {self._format_keywords()}"

    async def remove_chat_keyword(self, keyword: str) -> str:
        """General Tool: Remove a keyword from the chat keyword activation trigger.

        Args:
            keyword: The keyword or phrase to stop watching for (case-insensitive).

        Returns:
            str: Confirmation and the remaining active keywords.
        """
        cleaned = " ".join(keyword.split())
        if not cleaned:
            raise ModelRetry("keyword cannot be empty")
        removed = self._keywords.pop(cleaned.casefold(), None)
        if removed is None:
            return f"Keyword {cleaned!r} was not active. Active keywords: {self._format_keywords()}"
        print(f"[CHAT-KEYWORD] Removed keyword: {removed[0]!r}")
        return f"Removed chat activation keyword {removed[0]!r}. Active keywords: {self._format_keywords()}"

    async def get_chat_keywords(self) -> str:
        """General Tool: List all currently active chat activation keywords.

        Returns:
            str: The currently watched chat keywords, or (none) if none are active.
        """
        return f"Active chat activation keywords: {self._format_keywords()}"

    def get_tools(self) -> list[Tool]:
        return [
            Tool(self.add_chat_keyword, takes_ctx=False),
            Tool(self.remove_chat_keyword, takes_ctx=False),
            Tool(self.get_chat_keywords, takes_ctx=False),
        ]

    def on_chat_message(self, user: str, message: str) -> None:
        if self._pending is None or self._pending.done() or not self._keywords:
            return
        folded = message.casefold()
        for label, pattern in self._keywords.values():
            if pattern.search(folded):
                self._pending.set_result((label, user, message))
                return

    async def arm(self) -> TriggerContext:
        await asyncio.sleep(IGNORE_S)
        future: asyncio.Future[tuple[str, str, str]] = (
            asyncio.get_running_loop().create_future()
        )
        self._pending = future
        try:
            keyword, user, message = await future
        finally:
            if self._pending is future:
                self._pending = None
        print(f"[CHAT-KEYWORD] Matched {keyword!r} from {user}")
        prompt = chat_messages_block(
            f"Chat keyword {encode_chat_field(keyword)} matched a message.",
            [{"user": user, "message": message}],
        )
        return TriggerContext(
            priority=self.priority,
            modality="text",
            prompt=prompt,
            addendum_prompt=CHAT_KEYWORD_ADDENDUM,
        )
