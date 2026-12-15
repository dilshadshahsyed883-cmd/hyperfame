"""Registry for independently enabled HyperFame application modules."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class FeatureState(str, Enum):
    DISABLED = "disabled"
    AVAILABLE = "available"
    NEEDS_DEPENDENCY = "needs_dependency"
    NOT_IMPLEMENTED = "not_implemented"


@dataclass(frozen=True)
class FeatureInfo:
    key: str
    title: str
    description: str
    state: FeatureState
    detail: str = ""


class FeatureRegistry:
    """Tracks feature availability without making optional modules mandatory."""

    def __init__(self) -> None:
        self._features: dict[str, FeatureInfo] = {}

    def register(self, feature: FeatureInfo) -> None:
        self._features[feature.key] = feature

    def get(self, key: str) -> FeatureInfo | None:
        return self._features.get(key)

    def all(self) -> tuple[FeatureInfo, ...]:
        return tuple(self._features.values())
