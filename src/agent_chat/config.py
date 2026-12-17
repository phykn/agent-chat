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
    for key in ("port", "max_agent_turns"):
        if type(cfg[key]) is not int or not 0 < cfg[key] < 65536:
            raise ValueError(f"{path}: {key} must be a positive integer")
    return cfg
