"""Native Python C Builder module with lazy GUI exports.

Headless data/bridge imports must not require PySide6. The GUI host is loaded
only when CBuilderHost is explicitly requested.
"""

from .models import CBuilderPreferences

__all__ = ["CBuilderHost", "CBuilderPreferences"]


def __getattr__(name: str):
    if name == "CBuilderHost":
        from .host import CBuilderHost
        return CBuilderHost
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
