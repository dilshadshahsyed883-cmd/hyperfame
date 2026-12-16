"""Native Python C Builder module with lazy desktop-host loading."""

from .models import CBuilderPreferences

__all__ = ["CBuilderHost", "CBuilderPreferences"]


def __getattr__(name: str):
    if name == "CBuilderHost":
        from .host import CBuilderHost
        return CBuilderHost
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
