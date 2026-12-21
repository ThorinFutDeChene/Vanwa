#!/usr/bin/env bash
# Build inside a Debian 13 container from Ubuntu without modifying host disks.
set -euo pipefail
cd "$(dirname "$(realpath "$0")")/.."
project="$PWD"
command -v docker >/dev/null || { echo "Installer Docker sur Ubuntu (sudo apt install docker.io)."; exit 1; }
mkdir -p "$project/dist"
echo "Construction Debian Live amd64 de RECETTE (simulation uniquement)."
docker run --rm --privileged -v "$project:/src:ro" -v "$project/dist:/out" debian:13   bash /src/scripts/build-inside.sh
