"""Local backend launcher: load private configuration without exporting shell secrets.

Run from the repository root: backend/.venv/bin/python -m backend.run --reload
Only this explicit launcher reads backend/.env. App imports/tests do not.
The file uses literal NAME=VALUE lines, with optional matching quotes and no
shell evaluation, interpolation or inline comments.
"""
import argparse
import os
import stat
from pathlib import Path

import uvicorn

ENV_PATH = Path(__file__).resolve().parent / ".env"
PROVIDER_NAMES = ("AI_DECISION_PROVIDER", "AI_TEXT_PROVIDER", "AI_VISION_PROVIDER", "AI_REVIEWER_PROVIDER")
ALLOWED_NAMES = {"OPENAI_API_KEY", "DATABASE_PATH", "YAHOO_FEED_ENABLED", "YAHOO_STREAM_ENABLED", "YAHOO_POLL_SECONDS",
                 "VOICE_PROVIDER", "VOICE_LIVE_ENABLED"}
ALLOWED_NAMES.update(("LIVE_VERIFICATION_ENABLED", "LIVE_VERIFICATION_RUN_ID"))
for _role in ("DECISION", "TEXT", "VISION", "REVIEWER"):
    ALLOWED_NAMES.update("AI_" + _role + suffix for suffix in ("_PROVIDER", "_MODEL", "_TIMEOUT_SECONDS"))
ALLOWED_NAMES.update(("AI_TEXT_API_KEY", "AI_VISION_API_KEY", "AI_REVIEWER_API_KEY"))


def load_backend_environment(path=ENV_PATH):
    """Load an owner-private file into this process only; explicit environment wins."""
    path = Path(path)
    if path.is_symlink():
        raise ValueError("Backend environment file must not be a symbolic link")
    if path.exists():
        with path.open(encoding="utf-8") as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) & 0o077:
                raise ValueError("Backend environment file must be private; run chmod 600 backend/.env")
            if hasattr(os, "getuid") and info.st_uid != os.getuid():
                raise ValueError("Backend environment file must be owned by the current user")
            content = source.read(65_537)
        if len(content) > 65_536:
            raise ValueError("Backend environment file exceeds the supported size")
        values = {}
        for number, raw in enumerate(content.splitlines(), 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            name, separator, value = line.partition("=")
            name, value = name.strip(), value.strip()
            if not separator or name not in ALLOWED_NAMES or name in values:
                raise ValueError(f"Invalid or duplicate backend environment setting on line {number}")
            if value.startswith(("'", '"')):
                if len(value) < 2 or value[-1] != value[0]:
                    raise ValueError(f"Unmatched quote in backend environment setting on line {number}")
                value = value[1:-1]
            if any(ord(character) < 32 or ord(character) == 127 for character in value):
                raise ValueError(f"Invalid backend environment value on line {number}")
            if name.endswith("API_KEY") and any(character.isspace() for character in value):
                raise ValueError(f"Credential must contain no whitespace on line {number}")
            values[name] = value
        # Validate every line before changing this process's environment.
        for name, value in values.items():
            os.environ.setdefault(name, value)
    for name in PROVIDER_NAMES:
        os.environ.setdefault(name, "mock")
    os.environ.setdefault("VOICE_PROVIDER", "mock")
    os.environ.setdefault("VOICE_LIVE_ENABLED", "false")
    os.environ.setdefault("LIVE_VERIFICATION_ENABLED", "false")


def main():
    parser = argparse.ArgumentParser(description="Start FastAPI with private backend/.env settings")
    parser.add_argument("--reload", action="store_true", help="Reload backend source changes during development")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    try:
        load_backend_environment()
    except (OSError, UnicodeError, ValueError) as error:
        # File/parse errors contain no setting values or API key.
        parser.error(str(error))
    uvicorn.run("backend.app.main:app", host="127.0.0.1", port=args.port, reload=args.reload,
                **({"reload_dirs": [str(Path(__file__).resolve().parent / "app")]} if args.reload else {}))


if __name__ == "__main__":
    main()
