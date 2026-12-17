"""C Builder production-planning and visual-style preferences."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from math import isfinite
from typing import Any


@dataclass
class CBuilderPreferences:
    video_percent: float = 70.0
    image_percent: float = 30.0
    opening_video_percent: float = 65.0
    ending_video_percent: float = 5.0
    scene_seconds: float = 4.0
    intro_mode: str = "automatic"
    intro_duration: float = 0.0
    intro_min_seconds: float = 2.0
    intro_max_seconds: float = 3600.0
    intro_asset_id: str = ""
    intro_narration_asset_id: str = ""
    intro_music_asset_id: str = ""
    intro_music_volume: float = 0.15
    narration_asset_id: str = ""
    music_asset_id: str = ""
    music_enabled: bool = False
    music_volume: float = 0.15
    music_supporting_volume: float = 0.05
    image_min_seconds: float = 3.0
    image_max_seconds: float = 5.0
    video_min_seconds: float = 2.5
    video_max_seconds: float = 4.0
    max_consecutive_video: int = 3
    max_consecutive_image: int = 0
    repeat_limit: int = 3
    random_seed: int = 1
    output_folder: str = "exports"
    captions_enabled: bool = True
    caption_font: str = "Arial"
    caption_size: int = 48
    caption_color: str = "#FFFFFF"
    caption_outline: str = "#000000"
    caption_position: str = "bottom"
    caption_weight: int = 700
    caption_italic: bool = False
    caption_align: str = "center"
    caption_stroke_width: float = 2.0
    caption_shadow: bool = True
    caption_background: str = ""
    caption_background_opacity: float = 0.75
    caption_background_padding_x: float = 0.025
    caption_background_padding_y: float = 0.012
    caption_background_radius: float = 0.015
    caption_tracking: float = 0.0
    caption_line_height: float = 1.2
    caption_opacity: float = 1.0
    caption_max_width: float = 0.84
    caption_animation: str = "none"
    fit_mode: str = "cover"
    background_color: str = "#000000"
    transition: str = "cut"
    opacity: float = 1.0

    def validate(self) -> "CBuilderPreferences":
        numeric = {
            "video percentage": (self.video_percent, 0.0, 100.0),
            "image percentage": (self.image_percent, 0.0, 100.0),
            "opening video percentage": (self.opening_video_percent, 0.0, 100.0),
            "ending video percentage": (self.ending_video_percent, 0.0, 100.0),
            "scene duration": (self.scene_seconds, 0.25, 300.0),
            "intro duration": (self.intro_duration, 0.0, 3600.0),
            "intro minimum duration": (self.intro_min_seconds, 0.1, 3600.0),
            "intro maximum duration": (self.intro_max_seconds, 0.1, 3600.0),
            "image minimum duration": (self.image_min_seconds, 0.1, 3600.0),
            "image maximum duration": (self.image_max_seconds, 0.1, 3600.0),
            "video minimum duration": (self.video_min_seconds, 0.1, 3600.0),
            "video maximum duration": (self.video_max_seconds, 0.1, 3600.0),
            "music volume": (self.music_volume, 0.0, 1.0),
            "supporting music volume": (self.music_supporting_volume, 0.0, 1.0),
            "intro music volume": (self.intro_music_volume, 0.0, 1.0),
            "opacity": (self.opacity, 0.0, 1.0),
            "caption stroke width": (self.caption_stroke_width, 0.0, 20.0),
            "caption background opacity": (self.caption_background_opacity, 0.0, 1.0),
            "caption background horizontal padding": (self.caption_background_padding_x, 0.0, 0.2),
            "caption background vertical padding": (self.caption_background_padding_y, 0.0, 0.2),
            "caption background radius": (self.caption_background_radius, 0.0, 0.2),
            "caption tracking": (self.caption_tracking, -0.05, 0.2),
            "caption line height": (self.caption_line_height, 0.5, 3.0),
            "caption opacity": (self.caption_opacity, 0.0, 1.0),
            "caption maximum width": (self.caption_max_width, 0.2, 1.0),
        }
        for label, (value, low, high) in numeric.items():
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not isfinite(value)
                or not low <= value <= high
            ):
                raise ValueError(f"C Builder {label} must be between {low:g} and {high:g}.")

        if abs(self.video_percent + self.image_percent - 100.0) > 0.001:
            raise ValueError("Image and video percentages must total 100.")
        if self.intro_mode not in {"disabled", "automatic"}:
            raise ValueError("Intro mode must be disabled or automatic.")
        if self.intro_min_seconds > self.intro_max_seconds:
            raise ValueError("Intro minimum duration cannot exceed its maximum.")
        if self.intro_duration and not (
            self.intro_min_seconds <= self.intro_duration <= self.intro_max_seconds
        ):
            raise ValueError("Intro target duration must be within its configured minimum and maximum.")
        if self.image_min_seconds > self.image_max_seconds:
            raise ValueError("Image minimum duration cannot exceed its maximum.")
        if self.video_min_seconds > self.video_max_seconds:
            raise ValueError("Video minimum duration cannot exceed its maximum.")

        for label, value in (
            ("maximum consecutive videos", self.max_consecutive_video),
            ("maximum consecutive images", self.max_consecutive_image),
            ("media repeat limit", self.repeat_limit),
        ):
            if type(value) is not int or not 0 <= value <= 10000:
                raise ValueError(f"C Builder {label} must be an integer from 0 to 10000.")
        if type(self.random_seed) is not int or not 0 <= self.random_seed <= 2**63 - 1:
            raise ValueError("C Builder random seed must be an integer from 0 to 2^63-1.")
        if not isinstance(self.output_folder, str) or len(self.output_folder) > 4096:
            raise ValueError("Output folder must be a path string no longer than 4096 characters.")
        if any(ord(char) < 32 for char in self.output_folder):
            raise ValueError("Output folder cannot contain control characters.")

        if type(self.caption_size) is not int or not 8 <= self.caption_size <= 240:
            raise ValueError("Caption size must be between 8 and 240.")
        if self.caption_position not in {"top", "center", "bottom"}:
            raise ValueError("Unsupported caption position.")
        if type(self.caption_weight) is not int or self.caption_weight not in {100, 200, 300, 400, 500, 600, 700, 800, 900}:
            raise ValueError("Caption font weight must be a standard value from 100 to 900.")
        if self.caption_align not in {"left", "center", "right"}:
            raise ValueError("Caption alignment must be left, center or right.")
        if self.caption_animation not in {"none", "fade-in", "fade-out", "fade-in-out", "pop-in", "slide-up"}:
            raise ValueError("Unsupported caption animation preset.")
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
        if self.caption_background:
            if not isinstance(self.caption_background, str) or len(self.caption_background) != 7 or not self.caption_background.startswith("#"):
                raise ValueError("Caption background must be blank or use #RRGGBB.")
            try:
                int(self.caption_background[1:], 16)
            except ValueError as exc:
                raise ValueError("Caption background must be blank or use #RRGGBB.") from exc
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
