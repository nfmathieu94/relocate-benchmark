#!/usr/bin/bash -l
# TELR environment (sourced by run.sh). Uses telr already on PATH (tests);
# otherwise an apptainer shim for the pinned BioContainer image in
# callers/telr/images/telr.sif (bioconda telr 1.1). Not pulled yet (needs approval).
if ! command -v telr >/dev/null 2>&1; then
  _sif="${ADAPTER_DIR:-callers/telr}/images/telr.sif"
  command -v apptainer >/dev/null 2>&1 || module load apptainer >/dev/null 2>&1 || true
  if [[ ! -f "$_sif" ]] || ! command -v apptainer >/dev/null 2>&1; then
    echo "ERROR: no telr on PATH and no image at $_sif" >&2
    exit 127
  fi
  _shim="$(mktemp -d "${TMPDIR:-/tmp}/telr-shim.XXXXXX")"
  printf '#!/usr/bin/bash\nexec apptainer exec --bind /bigdata,/rhome,/scratch %q telr "$@"\n' \
    "$(readlink -f "$_sif")" > "$_shim/telr"
  chmod +x "$_shim/telr"
  export PATH="$_shim:$PATH"
fi
