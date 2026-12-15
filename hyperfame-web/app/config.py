from dataclasses import dataclass
import os
from urllib.parse import urlsplit

# Bridge HyperFame deployment settings to unchanged legacy module settings.
for _name, _value in tuple(os.environ.items()):
    if _name.startswith("HYPERFAME_"):
        os.environ.setdefault("CONCAT_" + _name[len("HYPERFAME_"):], _value)

@dataclass(frozen=True)
class Settings:
    origin: str
    app_name: str = "HyperFame Web"

def load_settings() -> Settings:
    raw = os.getenv("HYPERFAME_WEB_PUBLIC_ORIGIN", "https://localhost").strip().rstrip("/")
    parsed = urlsplit(raw)
    if (parsed.scheme != "https" or not parsed.netloc or parsed.path or
            parsed.query or parsed.fragment or parsed.username or parsed.password):
        raise ValueError("HYPERFAME_WEB_PUBLIC_ORIGIN must be an HTTPS origin")
    return Settings(origin=raw)
