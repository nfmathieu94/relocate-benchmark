"""How a configured caller runs: a real run, a replay of cached results, or a frozen copy.

Shared by pipeline/write_caller_version.py (records it) and bench/bundle.py
(refuses full tier for anything but "run"). The adapter rule is the pipeline's
own (pipeline/config_env.py _adapter_key and _adapter).
"""
from __future__ import annotations

from pathlib import Path

MODES = ("run", "replay", "frozen")


def adapter_dir(block: dict, caller: str) -> str:
    """The adapter directory as configured (repo-relative), default callers/<caller>."""
    return block.get("adapter") or f"callers/{caller}"


def adapter_key(block: dict, caller: str) -> str:
    """adapter_type, else the adapter directory's name (default callers/<caller>)."""
    return block.get("adapter_type") or Path(adapter_dir(block, caller)).name


def caller_mode(block: dict, caller: str) -> str:
    """'replay' if the caller config has replay_manifest, 'frozen' for the frozen adapter,
    else 'run'."""
    if "replay_manifest" in block:
        return "replay"
    if adapter_key(block, caller) == "frozen":
        return "frozen"
    return "run"
