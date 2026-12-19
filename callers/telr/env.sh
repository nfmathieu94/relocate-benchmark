#!/usr/bin/bash -l
# TELR environment (sourced by run.sh). Uses telr already on PATH (tests);
# otherwise the pixi environment env/callers/telr (bioconda telr 1.1, lockfile
# committed). Not created yet (needs user approval).
if ! command -v telr >/dev/null 2>&1; then
  _manifest="env/callers/telr/pixi.toml"
  if [[ ! -f "$_manifest" ]] || ! command -v pixi >/dev/null 2>&1; then
    echo "ERROR: no telr on PATH and no pixi environment at $_manifest" >&2
    exit 127
  fi
  eval "$(pixi shell-hook --frozen --manifest-path "$_manifest")"
fi
# TELR's final export_env step calls `conda env export`; answer it from the pixi env.
export PATH="$(readlink -f "${ADAPTER_DIR:-callers/telr}/bin"):$PATH"
