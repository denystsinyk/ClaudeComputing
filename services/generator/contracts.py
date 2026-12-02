"""Small, versioned generation request and package contracts."""

import random
from dataclasses import dataclass


TOPICS = (
    "collections", "strings", "files", "application_logic", "algorithms",
    "concurrency", "systems_concepts",
)
STYLES = ("implementation", "debugging", "codebase_extension")
DIFFICULTIES = ("easy", "medium", "hard")
DURATIONS = (15, 30, 60)


@dataclass(frozen=True)
class GenerationRequest:
    topic: str
    style: str
    difficulty: str
    duration: int
    notes: str

    @classmethod
    def parse(cls, data: dict) -> "GenerationRequest":
        if not isinstance(data, dict) or not set(data).issubset({"topic", "style", "difficulty", "duration", "notes"}):
            raise ValueError("invalid_generation_options")
        data = {"topic": "random", "style": "random", "difficulty": "medium", "duration": 30,
                "notes": "", **data}
        topic, style = data["topic"], data["style"]
        if (topic not in (*TOPICS, "random") or style not in (*STYLES, "random")
            or data["difficulty"] not in DIFFICULTIES or type(data["duration"]) is not int
            or data["duration"] not in DURATIONS or not isinstance(data["notes"], str)
            or len(data["notes"]) > 2000 or "\0" in data["notes"]):
            raise ValueError("invalid_generation_options")
        return cls(topic, style, data["difficulty"], data["duration"], data["notes"])

    def resolved(self) -> "GenerationRequest":
        return GenerationRequest(
            random.choice(TOPICS) if self.topic == "random" else self.topic,
            random.choice(STYLES) if self.style == "random" else self.style,
            self.difficulty, self.duration, self.notes,
        )
