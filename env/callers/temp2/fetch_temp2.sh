#!/usr/bin/bash
# Clone TEMP2 at the pinned commit into src/ (run from env/callers/temp2 by `pixi run fetch`).
# Idempotent: an existing src/ must already be at the pinned commit, or this refuses.
set -euo pipefail
URL="https://github.com/weng-lab/TEMP2.git"
COMMIT="01c126c35dabbaa48610c78d53510f57a9b0777f"   # tag v1.0.3
if [[ -d src/.git ]]; then
  have="$(git -C src rev-parse HEAD)"
  if [[ "$have" != "$COMMIT" ]]; then
    echo "ERROR: src/ is at $have, not the pinned $COMMIT; move it aside" >&2
    exit 1
  fi
  if [[ -n "$(git -C src status --porcelain)" ]]; then
    echo "ERROR: src/ has local modifications" >&2
    exit 1
  fi
  echo "TEMP2 already at $COMMIT"
  exit 0
fi
git clone --quiet "$URL" src.tmp
git -C src.tmp checkout --quiet "$COMMIT"
[[ "$(git -C src.tmp rev-parse HEAD)" == "$COMMIT" ]]
mv src.tmp src
echo "TEMP2 cloned at $COMMIT"
