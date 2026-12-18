import tomllib
from pathlib import Path


def read_config(home):
    cfg = tomllib.loads((Path(__file__).parent / "config.toml").read_text())
    path = Path(home) / "config.toml"
    user = tomllib.loads(path.read_text()) if path.exists() else {}
    unknown = set(user) - set(cfg)
    if unknown:
        raise ValueError(f"{path}: unknown keys {sorted(unknown)}")
    cfg.update(user)
    for key, low, high in (("port", 1, 65535), ("max_agent_turns", 1, 100)):
        if type(cfg[key]) is not int or not low <= cfg[key] <= high:
            raise ValueError(f"{path}: {key} must be a whole number from {low} to {high}")
    return cfg
