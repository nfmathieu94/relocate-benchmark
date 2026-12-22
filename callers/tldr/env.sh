#!/usr/bin/bash -l
# TLDR environment (sourced by run.sh). Uses tldr already on PATH (tests); otherwise
# activates the pixi environment ${COMPETITOR_ENV_ROOT:-env/callers}/${TLDR_ENV_NAME:-tldr}
# (locked; tldr @ 46d9718). TLDR_ENV_NAME=tldr-authorpins selects the control environment
# pinned to TLDR's own tldr.yml versions (user approval 2026-12-21; fairness check).
if ! command -v tldr >/dev/null 2>&1; then
  competitor_activate_env "${TLDR_ENV_NAME:-tldr}"
fi
