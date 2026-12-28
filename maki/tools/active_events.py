import threading
from collections import deque
from typing import Any

from pydantic_ai import Tool
from pydantic_ai.exceptions import ModelRetry

_MAX_ACTIVE_EVENTS = 100
_MAX_EVENT_CHARS = 500


class ActiveEvents:
    """In-memory, per-stream list of what Maki has observed happening on stream."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stream_id: str | None = None
        self._events: deque[str] = deque(maxlen=_MAX_ACTIVE_EVENTS)

    def on_summary(self, msg: dict[str, Any]) -> None:
        stream_id = msg.get("streamId")
        if isinstance(stream_id, str) and stream_id:
            with self._lock:
                if self._stream_id not in (None, stream_id):
                    self._events.clear()
                    print(
                        f"[EVENTS] Stream changed ({self._stream_id} -> {stream_id}); "
                        "cleared active events"
                    )
                self._stream_id = stream_id

    def add_active_event(self, event: str) -> str:
        """General Tool: Temporarily memoize something happening on stream right now.

        Active events are kept in memory and cleared when a new stream is
        detected via the summariser. If an event is important enough to keep
        long-term, also use `remember_memory`.

        Args:
            event: A short description of what is happening or what you observed on stream
                (max 500 characters).

        Returns:
            str: Confirmation that the event was recorded.
        """
        event = event.strip()
        if not event:
            raise ModelRetry("event cannot be empty")
        if len(event) > _MAX_EVENT_CHARS:
            raise ModelRetry(f"event exceeds {_MAX_EVENT_CHARS} characters")
        with self._lock:
            dropped = len(self._events) == _MAX_ACTIVE_EVENTS
            self._events.append(event)
            total = len(self._events)
        print(
            f"[EVENTS] Recorded active event: {event[:120]}"
            f"{'...' if len(event) > 120 else ''}"
        )
        if dropped:
            return (
                f"Active event recorded; oldest event dropped "
                f"(latest {_MAX_ACTIVE_EVENTS} kept)."
            )
        return f"Active event recorded ({total} total)."

    def get_active_events(self) -> str:
        """General Tool: Fetch all in-memory active events you have recorded.

        Returns:
            str: All active events, or a note that none have been recorded yet.
        """
        with self._lock:
            if not self._events:
                return "No active events recorded for this stream yet."
            events = list(self._events)
        prefix = ""
        if len(events) == _MAX_ACTIVE_EVENTS:
            prefix = (
                f"Note: only the latest {_MAX_ACTIVE_EVENTS} active events are kept.\n"
            )
        return prefix + "\n".join(f"- {event}" for event in events)

    def get_tools(self) -> list[Tool]:
        return [
            Tool(self.add_active_event, takes_ctx=False),
            Tool(self.get_active_events, takes_ctx=False),
        ]
