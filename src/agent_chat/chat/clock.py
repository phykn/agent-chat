from datetime import UTC, datetime, timedelta


def ago(**time):
    return (datetime.now(UTC) - timedelta(**time)).isoformat(timespec="seconds")


def later(at, **time):
    return (datetime.fromisoformat(at) + timedelta(**time)).isoformat(timespec="seconds")
