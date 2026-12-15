"""C Builder planning and visual-style preferences."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from math import isfinite
from typing import Any


@dataclass
class CBuilderPreferences:
    video_percent: float = 70.0
    image_percent: float = 30.0
    scene_seconds: float = 4.0
    intro_duration: float = 0.0
    intro_asset_id: str = ""
    intro_narration_asset_id: str = ""
    intro_music_asset_id: str = ""
    intro_music_volume: float = 0.15
    narration_asset_id: str = ""
    music_asset_id: str = ""
    music_enabled: bool = False
    music_volume: float = 0.15
    captions_enabled: bool = True
    caption_font: str = "Arial"
    caption_size: int = 48
    caption_color: str = "#FFFFFF"
    caption_outline: str = "#000000"
    caption_position: str = "bottom"
    fit_mode: str = "cover"
    background_color: str = "#000000"
    transition: str = "cut"
    opacity: float = 1.0

    def validate(self) -> "CBuilderPreferences":
        numeric = {
            "video percentage": (self.video_percent, 0.0, 100.0),
            "image percentage": (self.image_percent, 0.0, 100.0),
            "scene duration": (self.scene_seconds, 0.25, 300.0),
            "intro duration": (self.intro_duration, 0.0, 3600.0),
            "music volume": (self.music_volume, 0.0, 1.0),
            "intro music volume": (self.intro_music_volume, 0.0, 1.0),
            "opacity": (self.opacity, 0.0, 1.0),
        }
        for label, (value, low, high) in numeric.items():
            if not isinstance(value, (int, float)) or not isfinite(value) or not low <= value <= high:
                raise ValueError(f"C Builder {label} must be between {low:g} and {high:g}.")
        if abs(self.video_percent + self.image_percent - 100.0) > 0.001:
            raise ValueError("Image and video percentages must total 100.")
        if type(self.caption_size) is not int or not 8 <= self.caption_size <= 240:
            raise ValueError("Caption size must be between 8 and 240.")
        if self.caption_position not in {"top", "center", "bottom"}:
            raise ValueError("Unsupported caption position.")
        if self.fit_mode not in {"contain", "cover", "stretch"}:
            raise ValueError("Unsupported scene fit mode.")
        if self.transition not in {"cut", "cross-fade", "fade-black", "push", "wipe"}:
            raise ValueError("Unsupported transition.")
        for label, color in (
            ("caption", self.caption_color),
            ("caption outline", self.caption_outline),
            ("background", self.background_color),
        ):
            if not isinstance(color, str) or len(color) != 7 or not color.startswith("#"):
                raise ValueError(f"{label.title()} color must use #RRGGBB.")
            try:
                int(color[1:], 16)
            except ValueError as exc:
                raise ValueError(f"{label.title()} color must use #RRGGBB.") from exc
        return self

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return asdict(self)

    @classmethod
    def from_dict(cls, value: Any) -> "CBuilderPreferences":
        if not isinstance(value, dict):
            return cls()
        allowed = cls.__dataclass_fields__.keys()
        clean = {key: item for key, item in value.items() if key in allowed}
        try:
            return cls(**clean).validate()
        except (TypeError, ValueError):
            return cls()
