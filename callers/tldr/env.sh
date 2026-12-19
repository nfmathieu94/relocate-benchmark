#!/usr/bin/bash -l
# TLDR environment (sourced by run.sh). Uses tldr already on PATH (tests); otherwise
# activates the pixi environment env/callers/tldr (locked; tldr @ 46d9718).
if ! command -v tldr >/dev/null 2>&1; then
  _manifest="env/callers/tldr/pixi.toml"
  if [[ ! -f "$_manifest" ]] || ! command -v pixi >/dev/null 2>&1; then
    echo "ERROR: no tldr on PATH and no pixi environment at $_manifest" >&2
    exit 127
  fi
  eval "$(pixi shell-hook --frozen --manifest-path "$_manifest")"
fi
