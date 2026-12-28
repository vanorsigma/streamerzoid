from __future__ import annotations

import math
import os
import random
import threading
from dataclasses import dataclass
from typing import Any

import torch
from laya.agent import Agent

LAYA_MODEL_ID = "convaiinnovations/laya"
RATING_MIN = -50.0
RATING_MAX = 50.0
BLUSH_THRESHOLD = 0.50
PIN_WORTHY_THRESHOLD = 0.55

QUESTIONS: dict[str, dict[str, Any]] = {
    "mood": {
        "type": "choice",
        "instructions": "Classify the primary emotion or tone of this Twitch chat message.",
        "criteria": {
            "neutral": "plain question, status update, brief filler, or calm matter-of-fact remark",
            "happy": "friendly greeting, cheerful, warm, upbeat, or appreciative",
            "love": "affectionate, adoring, sweet compliment, or heartfelt gratitude",
            "excited": "hyped, celebrating, cheering, or enthusiastic excitement",
            "smug": "playful teasing, cheeky banter, flirting, or mischievous joke",
            "surprised": "shocked, amazed, startled, or confused disbelief",
            "sad": "sad, upset, sorry, lonely, or disappointed",
            "angry": "angry, hostile, insulting, toxic, or frustrated",
            "sleepy": "tired, sleepy, yawning, exhausted, or cozy late-night vibe",
        },
    },
    "blush": {
        "type": "noul",
        "instructions": (
            "Is this message affectionate, flirty, romantic, "
            "or giving cute praise or pets?"
        ),
    },
    "gesture": {
        "type": "choice",
        "instructions": "What social action is the chatter doing in this message?",
        "criteria": {
            "wave": "saying hello, hi, goodbye, welcome, or brb",
            "sparkle": "cheering, celebrating, hype, amazement, or sharing exciting news",
            "paws": "giving cute affection, pets, love, cozy comfort, or warm gratitude",
            "swat": "insulting, arguing, angry rant, or cheeky playful teasing",
            "none": "asking a plain question, casual comment, short filler, or being sleepy",
        },
    },
    "rating": {
        "type": "score",
        "instructions": (
            "Rate how wholesome and innocent (seiso) versus lewd, weird, or mean "
            "this chat message is."
        ),
        "criteria": [
            "sexual, lewd, horny, toxic, abusive, or cruel",
            "weird, creepy, rude, insulting, or inappropriate",
            "neutral, plain, or ordinary chat",
            "friendly, cheerful, playful, or kind",
            "pure, innocent, adorable, sweet, and heartwarming",
        ],
    },
    "pin_worthy": {
        "type": "noul",
        "instructions": (
            "Is this message notable, funny, heartwarming, or important enough "
            "to highlight and pin in chat?"
        ),
        "criteria": {
            "false": "routine chat, greeting, short filler, or rude message",
            "true": (
                "memorable milestone, funny story, heartwarming praise, "
                "or important stream info"
            ),
        },
    },
}

_RATING_LEVELS = len(QUESTIONS["rating"]["criteria"])


@dataclass(frozen=True, slots=True)
class FaceParts:
    borders: tuple[tuple[str, str], ...]
    eyes: tuple[tuple[str, str], ...]
    mouths: tuple[str, ...]


MOOD_FACES: dict[str, FaceParts] = {
    "happy": FaceParts(
        borders=(("(=^", "^=)"), ("(^=", "=^)")),
        eyes=(("･", "･"), ("˃", "˂"), ("^", "^"), ("´", "`")),
        mouths=("ω", "ᴥ", "ㅅ", "▽"),
    ),
    "love": FaceParts(
        borders=(("(=^", "^=)"), ("(^=", "=^)")),
        eyes=(("♡", "♡"), ("♥", "♥"), ("˃", "˂"), ("´", "`")),
        mouths=("ω", "ᴥ", "▽"),
    ),
    "excited": FaceParts(
        borders=(("(=^", "^=)"), ("(^=", "=^)")),
        eyes=(("✧", "✧"), ("★", "★"), ("☆", "☆"), ("˃", "˂")),
        mouths=("▽", "ω", "ᴥ"),
    ),
    "smug": FaceParts(
        borders=(("(=^", "^=)"), ("(=", "=)")),
        eyes=(("Φ", "Φ"), ("¬", "¬"), ("￣", "￣"), ("ↀ", "ↀ")),
        mouths=("ω", "ᴥ", "ㅅ"),
    ),
    "surprised": FaceParts(
        borders=(("(=^", "^=)"), ("(=", "=)")),
        eyes=(("ﾟ", "ﾟ"), ("◉", "◉"), ("O", "O"), ("・", "・")),
        mouths=("o", "ω", "ｪ"),
    ),
    "sad": FaceParts(
        borders=(("(=^", "^=)"), ("(=", "=)")),
        eyes=(("；", "；"), ("╥", "╥"), ("T", "T"), ("´", "`")),
        mouths=("ω", "ｪ", "ㅅ"),
    ),
    "angry": FaceParts(
        borders=(("(=^", "^=)"), ("(=", "=)")),
        eyes=(("｀", "´"), ("ò", "ó"), ("╬", "╬"), (">", "<")),
        mouths=("ω", "益", "ｪ"),
    ),
    "sleepy": FaceParts(
        borders=(("(=^", "^=)"), ("(=", "=)")),
        eyes=(("-", "-"), ("˘", "˘"), ("ᴗ", "ᴗ"), ("－", "－")),
        mouths=("ω", "ᴥ", "ｪ"),
    ),
    "neutral": FaceParts(
        borders=(("(=^", "^=)"), ("(^=", "=^)"), ("(=", "=)")),
        eyes=(("･", "･"), ("・", "・"), ("•", "•"), ("ˊ", "ˋ")),
        mouths=("ω", "ᴥ", "ｪ", "ㅅ"),
    ),
}

BLUSH_CHEEKS: tuple[tuple[str, str], ...] = (
    ("〃", "〃"),
    ("*", "*"),
    ("˶", "˶"),
    ("///", "///"),
)

GESTURE_ARMS: dict[str, tuple[tuple[str, str], ...]] = {
    "none": (("", ""),),
    "paws": (("ฅ", "ฅ"), ("₍ฅ", "ฅ₎")),
    "wave": (("ฅ", "ﾉ"), ("", "ﾉ"), ("ヽ", "ﾉ")),
    "sparkle": (("✧", "✧"), ("☆", "☆"), ("♪", "♪"), ("♡", "♡")),
    "swat": (("Ψ", "Ψ"), ("ง", "ง"), ("ฅ", "Ψ")),
}

SLEEPY_ARMS: tuple[tuple[str, str], ...] = (("", "zzZ"), ("", ""))

MOOD_EMOJIS: dict[str, tuple[str, ...]] = {
    "happy": ("😺", "😸", "✨", "🌟", "😊", "🎵"),
    "love": ("😻", "❤️", "💖", "💕", "🥰", "🐾"),
    "excited": ("🎉", "🔥", "⚡", "🤩", "🎊", "🚀"),
    "smug": ("😼", "😏", "😈", "👀", "💅", "😹"),
    "surprised": ("🙀", "😮", "🤯", "❗", "👀", "💫"),
    "sad": ("😿", "🥺", "💧", "🫂", "🌧️", "💔"),
    "angry": ("😾", "💢", "😤", "🔥", "⚡", "🗯️"),
    "sleepy": ("😴", "💤", "🌙", "🛏️", "☕", "🥱"),
    "neutral": ("🐱", "🐾", "👀", "💭", "🐟", "✨"),
}


def parse_chat_state(content: str) -> dict[str, str]:
    if ": " in content:
        username, message = content.split(": ", 1)
        return {"username": username, "message": message}
    return {"message": content}


def score_to_rating(score: float, levels: int = _RATING_LEVELS) -> float:
    if not math.isfinite(score):
        return 0.0
    span = max(1, levels - 1)
    normalized = (score / span) * (RATING_MAX - RATING_MIN) + RATING_MIN
    return round(max(RATING_MIN, min(RATING_MAX, normalized)), 2)


def assemble_kaomoji(
    mood: str,
    blush: bool,
    gesture: str,
    rng: random.Random | None = None,
) -> str:
    chooser = rng or random
    face = MOOD_FACES.get(mood, MOOD_FACES["neutral"])
    left_border, right_border = chooser.choice(face.borders)
    left_eye, right_eye = chooser.choice(face.eyes)
    mouth = chooser.choice(face.mouths)
    left_cheek, right_cheek = chooser.choice(BLUSH_CHEEKS) if blush else ("", "")

    if mood == "sleepy" and gesture == "none":
        arms_pool = SLEEPY_ARMS
    else:
        arms_pool = GESTURE_ARMS.get(gesture, GESTURE_ARMS["none"])
    left_arm, right_arm = chooser.choice(arms_pool)

    return (
        f"{left_arm}{left_border}{left_cheek}{left_eye}"
        f"{mouth}{right_eye}{right_cheek}{right_border}{right_arm}"
    )


def pick_emoji(mood: str, rng: random.Random | None = None) -> str:
    chooser = rng or random
    return chooser.choice(MOOD_EMOJIS.get(mood, MOOD_EMOJIS["neutral"]))


class KikiEngine:
    def __init__(
        self,
        model_id: str = LAYA_MODEL_ID,
        device: str | None = None,
        rng: random.Random | None = None,
    ) -> None:
        os.environ.setdefault("LAYA_CUDA_AMP", "fp16")
        self.agent = Agent(model_id, device=device)
        assert isinstance(self.agent.model, torch.nn.Module)
        self.model: torch.nn.Module = self.agent.model
        fp32_rope = [
            (mod, buf_name, buf.detach().clone().to(dtype=torch.float32))
            for mod in self.model.modules()
            for buf_name, buf in mod.named_buffers(recurse=False)
            if "inv_freq" in buf_name
        ]
        self.model.to(dtype=torch.float16)
        for mod, buf_name, buf in fp32_rope:
            setattr(mod, buf_name, buf)
        device_type = (
            torch.device(self.agent.device).type
            if self.agent.device is not None
            else ""
        )
        if device_type == "cuda" and self.agent.amp_enabled:
            self.agent.dtype = torch.float16
        elif device_type == "cpu":
            self.agent.amp_enabled = False
        self.rng = rng or random.Random()
        self._lock = threading.Lock()

    def react(self, content: str) -> dict[str, Any]:
        with self._lock:
            answers = self.agent.predict(parse_chat_state(content), QUESTIONS)[
                "answers"
            ]
            mood = str(answers["mood"]["choice"])
            blush = float(answers["blush"]["noul"]) >= BLUSH_THRESHOLD
            gesture = str(answers["gesture"]["choice"])
            rating = score_to_rating(float(answers["rating"]["score"]))
            pin_worthy = float(answers["pin_worthy"]["noul"]) >= PIN_WORTHY_THRESHOLD

            return {
                "kamoji": assemble_kaomoji(mood, blush, gesture, self.rng),
                "emoji": pick_emoji(mood, self.rng),
                "rating": rating,
                "pin_worthy": pin_worthy,
            }
