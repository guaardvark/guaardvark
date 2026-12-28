#!/usr/bin/env bash
# Compiles app/src/main/materials/*.mat into app/src/main/assets/materials/*.filamat.
# Needs matc from the Filament release that matches "filament" in gradle/libs.versions.toml
# (https://github.com/google/filament/releases); a file made by another version is refused at run time.
#   tools/make_materials.sh path/to/filament/bin/matc
set -euo pipefail
matc="${1:?usage: tools/make_materials.sh path/to/matc}"
app="$(cd "$(dirname "$0")/.." && pwd)/app/src/main"
mkdir -p "$app/assets/materials"
for m in "$app"/materials/*.mat; do
    # OpenGL only: the camera picture reaches the renderer through a shared OpenGL texture.
    "$matc" -p mobile -a opengl -o "$app/assets/materials/$(basename "$m" .mat).filamat" "$m"
done
