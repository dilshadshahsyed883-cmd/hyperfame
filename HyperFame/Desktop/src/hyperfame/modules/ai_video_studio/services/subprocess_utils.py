from __future__ import annotations

import os
import subprocess


def hidden_subprocess_options() -> dict[str, int]:
    """Return process options that keep Windows console children invisible."""
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}
