import tomllib
from pathlib import Path

# Read once: a session that waits goes on while an update replaces the package under it.
DEFAULTS = tomllib.loads((Path(__file__).parent / "config.toml").read_text())


def read_config(home):
    cfg = dict(DEFAULTS)
    path = Path(home) / "config.toml"
    try:
        user = tomllib.loads(path.read_text()) if path.exists() else {}
    except ValueError as e:
        raise ValueError(f"{path}: {e}") from None
    # Auto-pause was removed; a config.toml saved by an older version still names it.
    user.pop("max_agent_turns", None)
    unknown = set(user) - set(cfg)
    if unknown:
        raise ValueError(f"{path}: unknown keys {sorted(unknown)}")
    cfg.update(user)
    if type(cfg["port"]) is not int or not 1 <= cfg["port"] <= 65535:
        raise ValueError(f"{path}: port must be a whole number from 1 to 65535")
    return cfg
