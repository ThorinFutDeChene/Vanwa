#!/usr/bin/env bash
# Offline, non-destructive Linux qualification for the exact candidate.
# Only synthetic fixtures and new files below a new output directory.
# No package installation, disk commands, Git push, Actions or publication.
set -Eeuo pipefail
umask 077
export PYTHONDONTWRITEBYTECODE=1 LC_ALL=C.UTF-8 GIT_OPTIONAL_LOCKS=0
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
cd "$ROOT"
if [[ $# != 2 ]]; then
  echo "Usage: $0 EXACT_COMMIT NEW_OUTPUT_DIRECTORY" >&2
  exit 2
fi
EXPECTED=$1
[[ "$EXPECTED" =~ ^[0-9a-f]{40}$ && $(git rev-parse HEAD) == "$EXPECTED" ]]
[[ -z $(git status --porcelain --untracked-files=all) ]]
git diff --quiet
git diff --cached --quiet
PYTHON=${PYTHON:-python3}
W=$(realpath -m -- "$2")
[[ "$W" != "$ROOT" && "$W" != "$ROOT/"* && ! -e "$W" ]]
mkdir -m 700 -- "$W"
trap 'rc=$?; echo "RECETTE_LOCALE_INTERROMPUE=$rc; journaux dans $W" >&2' ERR
{
  date -Is
  cat /etc/os-release
  "$PYTHON" --version
  git show -s --format='%H %T %s' HEAD
  "$PYTHON" -c 'from importlib.metadata import version; expected=dict(line.strip().split("==",1) for line in open("requirements-test.txt") if line.strip()); actual={name:version(name) for name in expected}; print(actual); assert actual==expected, "Dépendances de qualification différentes"'
} > "$W/identite.txt"
for script in scripts/*.sh; do bash -n "$script"; done
"$PYTHON" -m unittest discover -s tests -v > "$W/suite.log" 2>&1 || { tail -100 "$W/suite.log"; exit 1; }
tail -5 "$W/suite.log"
"$PYTHON" scripts/build-manager.py --output "$W/Vanwa-Portable" > "$W/build-manager.log" 2>&1
"$PYTHON" scripts/qualify-manager.py "$W/Vanwa-Portable" --expected-version 0.1.0-dev13 > "$W/qualify-manager.log" 2>&1
cat "$W/qualify-manager.log"
D="$W/vanwa-native-update-helper_0.1.0~dev12_all.deb"
"$PYTHON" scripts/build-native-update-helper.py "$D" > "$W/helper.log" 2>&1
"$PYTHON" scripts/build-native-update-helper.py "$D" --verify-only >> "$W/helper.log" 2>&1
cat "$W/helper.log"
sha256sum "$D" > "$W/helper.sha256"
# Optional Tk fixtures require a real local display. Unavailable is not green.
if "$PYTHON" -c 'import tkinter as tk; r=tk.Tk(); r.withdraw(); r.destroy()' >/dev/null 2>&1; then
  "$PYTHON" -m unittest discover -s tests -p 'test_p085bis*.py' -v > "$W/tk-p085bis.log" 2>&1
  echo 'RECETTE_TK_LOCALE_EXECUTEE=1 (lire les éventuels skips dans le journal)' | tee "$W/tk-etat.txt"
else
  echo 'RECETTE_TK_LOCALE_NON_EXECUTEE=1 (affichage indisponible)' | tee "$W/tk-etat.txt"
fi
[[ -z $(git status --porcelain --untracked-files=all) ]]
# Marker explicitly describes only automated fixture suite and local packaging.
printf 'RECETTE_LOGICIELLE_LOCALE_OK=1\nRECETTE_PHYSIQUE_NON_EXECUTEE=1\nPUBLICATION_NON_EXECUTEE=1\n' | tee "$W/resultat.txt"
printf 'Preuves : %s\n' "$W"
