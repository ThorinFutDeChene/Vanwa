#!/usr/bin/env bash
# On CI only, after exact artifacts and mandatory jobs have succeeded.
set -Eeuo pipefail
export GIT_TERMINAL_PROMPT=0 GH_PROMPT_DISABLED=1 PYTHONDONTWRITEBYTECODE=1
R=ThorinFutDeChene/Vanwa
B=release/vanwa-0.1.0-dev7-p08.3
T=v0.1.0-dev7
M=Vanwa-Manager-0.1.0-dev7-portable.zip
ROOT=$(cd "$(dirname "$0")/.." && pwd)
[[ "$GITHUB_REPOSITORY" == "$R" && "$GITHUB_REF" == "refs/heads/$B" ]]
[[ "$GITHUB_EVENT_NAME" == push || "$GITHUB_EVENT_NAME" == workflow_dispatch ]]
[[ $# == 1 && -d "$1" ]]
A=$(realpath "$1")
cd "$ROOT"
C=$(git rev-parse HEAD)
[[ "$C" == "$GITHUB_SHA" && -z "$(git status --porcelain --untracked-files=all)" ]]
[[ "$(git branch --show-current)" == "$B" ]]
git merge-base --is-ancestor 763680b03f8b4c53d516b6ac56bc86a457af8a89 "$C"
# Manager-only release; never ship a changed ISO in this lot.
python3 - "$A" "$M" <<'PYCODE'
import pathlib,sys,zipfile
root=pathlib.Path.cwd();d=pathlib.Path(sys.argv[1]);manager=sys.argv[2]
assert {p.name for p in d.iterdir()}=={manager}
assert (d/manager).is_file() and not (d/manager).is_symlink()
sys.path.insert(0,str(root/'app'));from portable_update import _zip_entries
with zipfile.ZipFile(d/manager) as z:
    assert z.testzip() is None
    _zip_entries(z)
    assert z.read('Manager/identity.py') == (root/'app/identity.py').read_bytes()
    assert z.read('Manager/update_view.py') == (root/'app/update_view.py').read_bytes()
print('VANWA_MANAGER_RELEASE_ASSET_OK=1')
PYCODE
(cd "$A"; sha256sum "$M" > SHA256SUMS)
ASSETS=("$A/$M" "$A/SHA256SUMS")
W=$(mktemp -d)
trap 'rm -rf -- "$W"' EXIT
python3 - "$W/assets.json" "${ASSETS[@]}" <<'PY'
import hashlib,json,pathlib,sys
rows=[]
for name in sys.argv[2:]:
 p=pathlib.Path(name)
 with p.open('rb') as f:digest=hashlib.file_digest(f,'sha256').hexdigest()
 rows.append(dict(name=p.name,size=p.stat().st_size,digest='sha256:'+digest,state='uploaded'))
pathlib.Path(sys.argv[1]).write_text(json.dumps(rows))
PY
# Scope strictly this exact branch/tag; no force, no main/STABLE writes.
main_before=$(git ls-remote --refs origin refs/heads/main)
stable_before=$(gh api --paginate "repos/$R/releases?per_page=100" --jq '.[] | select(.draft==false and .prerelease==false) | .tag_name' | sort)
[[ "$(git ls-remote --refs origin "refs/heads/$B" | awk '{print $1}')" == "$C" ]]
if [[ -z "$(git ls-remote --refs origin "refs/tags/$T")" ]]; then
 gh auth setup-git
 git -c user.name='Thorinux DEV CI' -c user.email='41898282+github-actions[bot]@users.noreply.github.com' tag -a "$T" "$C" -m 'Vanwa 0.1.0-dev7 P08.3 development prerelease'
 git push origin "refs/tags/$T:refs/tags/$T"
fi
TAG_SHA=$(git ls-remote --refs origin "refs/tags/$T" | awk '{print $1}')
[[ "$TAG_SHA" =~ ^[0-9a-f]{40}$ ]]
[[ "$(gh api "repos/$R/git/tags/$TAG_SHA" --jq '.object.sha')" == "$C" ]]
ID=$(gh api --paginate "repos/$R/releases?per_page=100" --jq ".[] | select(.tag_name==\"$T\") | .id")
if [[ -z "$ID" ]]; then
 ID=$(gh api --method POST "repos/$R/releases" -f tag_name="$T" -f target_commitish="$C" -f name='Vanwa Manager 0.1.0-dev7 — P08.3' -F draft=true -F prerelease=true -f make_latest=false -f body="$(cat docs/P08.3-release-notes.md)" --jq '.id')
fi
[[ "$ID" =~ ^[0-9]+$ ]]
check_assets() {
 gh api "repos/$R/releases/$ID" > "$W/release.json"
 jq -e --arg t "$T" '.tag_name==$t and .prerelease==true' "$W/release.json" >/dev/null
 python3 - "$W/assets.json" "$W/release.json" "$1" <<'PY'
import json,sys
wanted={a['name']:a for a in json.load(open(sys.argv[1]))}
remote=json.load(open(sys.argv[2]))['assets']
assert len(remote)==len({a['name'] for a in remote})
for a in remote:
 n=a['name']; assert n in wanted and all(a.get(k)==v for k,v in wanted[n].items()),f'Asset distant différent : {n}'
if sys.argv[3]=='complete':assert len(remote)==len(wanted),'Assets manquants'
PY
}
check_assets partial
if jq -e '.draft==true' "$W/release.json" >/dev/null; then
 for p in "${ASSETS[@]}"; do
  n=$(basename "$p")
  if ! jq -e --arg n "$n" '.assets[] | select(.name==$n)' "$W/release.json" >/dev/null; then
   gh release upload "$T" "$p" --repo "$R"
   check_assets partial
  fi
 done
 check_assets complete
 [[ "$(git ls-remote --refs origin "refs/heads/$B" | awk '{print $1}')" == "$C" ]]
 [[ "$(git ls-remote --refs origin refs/heads/main)" == "$main_before" ]]
 [[ "$(gh api --paginate "repos/$R/releases?per_page=100" --jq '.[] | select(.draft==false and .prerelease==false) | .tag_name' | sort)" == "$stable_before" ]]
 gh api --method PATCH "repos/$R/releases/$ID" -F draft=false -F prerelease=true -f make_latest=false --jq '{tag_name,draft,prerelease,html_url}'
fi
check_assets complete
jq -e '.draft==false and .prerelease==true' "$W/release.json" >/dev/null
[[ "$(git ls-remote --refs origin refs/heads/main)" == "$main_before" ]]
[[ "$(gh api --paginate "repos/$R/releases?per_page=100" --jq '.[] | select(.draft==false and .prerelease==false) | .tag_name' | sort)" == "$stable_before" ]]
echo VANWA_DEV7_PUBLICATION_OK=1
jq -r '.html_url, (.assets[] | [.name,.size,.digest] | @tsv)' "$W/release.json"
