import asyncio
import random
from collections import deque
from collections.abc import Callable

from config import MakiConfig
from triggers.base import Priority, Trigger, TriggerContext
from audio import capture_utterance
from prompts import AUTONOMOUS_ADDENDUM

_MAX_REASON_CHARS = 50
_MAX_EARLY_REASONS = 5
_AUTONOMOUS_TEXT_FALLBACK = (
    "You have autonomously activated. The streamer is unaware. "
    "Gather context (screenshot/chat) and perform one funny action, "
    "then terminate via inform_output."
)


class AutonomousTrigger(Trigger):
    name = "Autonomous"
    priority = Priority.AUTONOMOUS

    def __init__(self, get_config: Callable[[], MakiConfig]) -> None:
        self._get_config = get_config
        self._wake = asyncio.Event()
        self._early_reasons: deque[str] = deque(maxlen=_MAX_EARLY_REASONS)
        self._paused = False

    def _sample_delay(self) -> int:
        cfg = self._get_config()
        delay = int(random.gauss(cfg.autonomous_mean_s, cfg.autonomous_sd_s))
        return max(cfg.autonomous_min_s, min(cfg.autonomous_max_s, delay))

    def set_paused(self, paused: bool) -> None:
        if self._paused != paused:
            self._paused = paused
            self._wake.set()

    def reschedule(self) -> None:
        """Re-sample the delay, e.g. after the durations changed in config."""
        self._wake.set()

    def fire_early(self, reason: str) -> None:
        """Must be called on the event loop running arm()."""
        self._early_reasons.append(" ".join(reason.split())[:_MAX_REASON_CHARS])
        if not self._paused:
            self._wake.set()

    async def arm(self) -> TriggerContext:
        while True:
            if self._paused:
                self._wake.clear()
                await self._wake.wait()
                continue
            if self._early_reasons:
                break
            delay = self._sample_delay()
            print(f"[AUTONOMOUS] Timer set for {delay}s ({delay/60:.1f} min)")
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=delay)
            except TimeoutError:
                break
        reasons = list(self._early_reasons)
        self._early_reasons.clear()
        addendum = AUTONOMOUS_ADDENDUM
        if reasons:
            joined = "; ".join(reasons)
            print(f"[AUTONOMOUS] Fired early: {joined}")
            addendum += f"You were triggered early because: {joined}. React to it.\n\n"
        else:
            print("[AUTONOMOUS] Timer fired")
        try:
            audio = await asyncio.wait_for(capture_utterance(), timeout=8)
            return TriggerContext(
                priority=self.priority,
                modality="audio",
                prompt=audio,
                addendum_prompt=addendum,
            )
        except (TimeoutError, RuntimeError) as e:
            print(f"[AUTONOMOUS] Audio capture failed ({e}); using text fallback")
            return TriggerContext(
                priority=self.priority,
                modality="text",
                prompt=_AUTONOMOUS_TEXT_FALLBACK,
                addendum_prompt=addendum,
            )
