"""Validate a trusted, operator-owned TOML file before accepting traffic."""

import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Target:
    name: str
    protocol: str
    base_url: str
    model: str
    key_env: str
    timeout_s: float
    key: str = field(repr=False)


@dataclass(frozen=True)
class Profile:
    targets: tuple[Target, ...]
    budget_s: float


def require(ok, message):
    if not ok:
        raise ValueError(message)


def seconds(value):
    require(type(value) in (float, int) and 0 < value <= 300, "expected 0 < seconds <= 300")
    return float(value)


def load(path: Path, *, env: Mapping[str, str] | None = None) -> dict[str, Profile]:
    """Pass env=None only for offline rehearsal."""
    with path.open("rb") as source:
        config = tomllib.load(source)
    require(set(config) == {"targets", "profiles"}, "expected targets and profiles")
    for section in config.values():
        require(isinstance(section, dict) and section, "expected non-empty tables")
        for name, entry in section.items():
            require(re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name), "invalid entry name")
            require(isinstance(entry, dict), "expected a table")

    targets = {}
    for name, raw in config["targets"].items():
        require(
            set(raw) == {"protocol", "base_url", "model", "key_env", "timeout_s"},
            f"invalid fields in target {name}",
        )
        protocol, url, model, key_env = (
            raw[k] for k in ("protocol", "base_url", "model", "key_env")
        )
        require(
            all(isinstance(v, str) for v in (protocol, url, model, key_env)), "expected strings"
        )
        require(protocol in ("chat", "gemini"), "unknown protocol")
        require(
            re.fullmatch(r"[a-zA-Z0-9._:-]+", model) and model not in (".", ".."),
            "invalid model",
        )
        require(
            re.fullmatch(r"[A-Z][A-Z0-9_]*", key_env) and key_env != "ROUTER_TOKEN",
            "invalid key_env",
        )
        parts = urlsplit(url)
        require(
            url.isascii()
            and url.isprintable()
            and not any(c in url for c in " \\?#@")
            and parts.hostname
            and parts.port != 0
            and (
                parts.scheme == "https"
                or (parts.scheme == "http" and parts.hostname in ("127.0.0.1", "::1"))
            ),
            "use HTTPS or a loopback IP, without credentials, query or fragment",
        )
        key = "" if env is None else env.get(key_env, "")
        if env is not None:
            require(
                key
                and key.isascii()
                and key.isprintable()
                and not any(c.isspace() for c in key),
                f"missing or invalid {key_env}",
            )
        targets[name] = Target(
            name, protocol, url.rstrip("/"), model, key_env, seconds(raw["timeout_s"]), key
        )

    profiles = {}
    for name, raw in config["profiles"].items():
        require(set(raw) == {"targets", "budget_s"}, f"invalid fields in profile {name}")
        order = raw["targets"]
        require(
            isinstance(order, list)
            and order
            and all(isinstance(t, str) and t in targets for t in order),
            "expected known targets",
        )
        require(len(set(order)) == len(order), "duplicate target")
        profiles[name] = Profile(tuple(targets[t] for t in order), seconds(raw["budget_s"]))
    return profiles
