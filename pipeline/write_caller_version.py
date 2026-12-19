#!/usr/bin/env python3
# pipeline/write_caller_version.py
"""Record which caller version an array task is about to run.

Version: '<tag>+<shortrev>' if the caller repo HEAD is tagged, else '<shortrev>',
with '-dirty' when tracked files are modified; without a repo, the caller's
config `version` key; otherwise null (bench save then requires --version).
Mode: 'replay' (config has replay_manifest), 'frozen' (frozen adapter, lib/caller_mode.py)
or 'run'; bench save refuses full tier for anything but 'run'.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.caller_mode import caller_mode  # noqa: E402
from lib.config import load_config  # noqa: E402

LOCK_FILES = ("pixi.lock", "images.txt", "pinned-modules.txt")


def _git(repo, *args):
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def describe(cfg: dict, caller: str, repo: str, adapter_dir) -> dict:
    """Describe the caller about to run.

    'dirty' is present only when git checked the caller tree (version_source 'git');
    a config-declared or unknown version says nothing about local modifications.
    """
    block = cfg.get("callers", {}).get(caller)
    if block is None:
        raise SystemExit(f"ERROR: caller {caller!r} is not in the config")
    out = {"caller": caller, "version": None, "version_source": None,
           "caller_git_rev": None, "lock_sha256": {}, "mode": caller_mode(block, caller)}
    for name in LOCK_FILES:
        path = Path(adapter_dir) / name
        if path.is_file():
            out["lock_sha256"][name] = hashlib.sha256(path.read_bytes()).hexdigest()
    # Competitor callers keep their pixi environment in <repo>/env/callers/<adapter name>/
    # (docs/plans/2026-12-19-competitor-batch1.md); record its lock too.
    adapter_path = Path(adapter_dir).resolve()
    env_rel = Path("env") / "callers" / adapter_path.name / "pixi.lock"
    env_lock = adapter_path.parent.parent / env_rel
    if env_lock.is_file():
        out["lock_sha256"][env_rel.as_posix()] = hashlib.sha256(
            env_lock.read_bytes()).hexdigest()
    if repo:
        rev = _git(repo, "rev-parse", "HEAD")
        if rev is None:
            raise SystemExit(f"ERROR: git rev-parse failed for caller repo {repo}: it is not "
                             "a git checkout, or git refused it (e.g. 'dubious ownership')")
        status = _git(repo, "status", "--porcelain", "--untracked-files=no")
        if status is None:
            raise SystemExit(f"ERROR: git status failed for caller repo {repo}; "
                             "cannot tell whether it is clean")
        out["caller_git_rev"] = rev
        out["dirty"] = bool(status)
        tag = _git(repo, "describe", "--tags", "--exact-match", "HEAD")
        version = f"{tag}+{rev[:7]}" if tag else rev[:7]
        out["version"] = version + ("-dirty" if out["dirty"] else "")
        out["version_source"] = "git"
    elif block.get("version"):
        out["version"] = str(block["version"])
        out["version_source"] = "config"
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", required=True)
    ap.add_argument("--caller", required=True)
    ap.add_argument("--repo", default="", help="caller git checkout (RT3_REPO); empty if none")
    ap.add_argument("--adapter-dir", required=True)
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args(argv)
    record = describe(load_config(a.config), a.caller, a.repo, a.adapter_dir)
    # when this task recorded its version (UTC); bench save derives run_date from it
    record["recorded_at"] = (datetime.datetime.now(datetime.timezone.utc)
                             .replace(microsecond=0).isoformat())
    a.out.parent.mkdir(parents=True, exist_ok=True)
    tmp = a.out.with_suffix(a.out.suffix + ".tmp")
    tmp.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    os.replace(tmp, a.out)
    print(f"  caller version: {record['version']} (source={record['version_source']}, "
          f"dirty={record.get('dirty', 'unchecked')})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
