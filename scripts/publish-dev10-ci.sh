#!/usr/bin/env bash
# On CI only, after exact artifacts and mandatory jobs have succeeded.
set -Eeuo pipefail
export GIT_TERMINAL_PROMPT=0 GH_PROMPT_DISABLED=1 PYTHONDONTWRITEBYTECODE=1
R=ThorinFutDeChene/Vanwa
B=release/vanwa-0.1.0-dev10-p08.6
T=v0.1.0-dev10
I=Vanwa-v0.1.0-dev10-amd64.iso
M=Vanwa-Manager-0.1.0-dev10-portable.zip
ROOT=$(cd "$(dirname "$0")/.." && pwd)
[[ "$GITHUB_REPOSITORY" == "$R" && "$GITHUB_REF" == "refs/heads/$B" ]]
[[ "$GITHUB_EVENT_NAME" == push || "$GITHUB_EVENT_NAME" == workflow_dispatch ]]
[[ $# == 1 && -d "$1" ]]
A=$(realpath "$1")
cd "$ROOT"
C=$(git rev-parse HEAD)
[[ "$C" == "$GITHUB_SHA" && -z "$(git status --porcelain --untracked-files=all)" ]]
[[ "$(git branch --show-current)" == "$B" ]]
git merge-base --is-ancestor ef89590a39cb6ccb97d1f37556551a9e7d60dc6c "$C"
# Before any write, revalidate metadata, exact source inventory and archive.
python3 - "$A" "$I" "$M" "$C" "$B" <<'PY'
import hashlib,importlib.util,json,pathlib,re,sys,zipfile
d,iso,manager,c,b=sys.argv[1:];d=pathlib.Path(d);root=pathlib.Path.cwd()
expected={iso,iso+'.sha256',iso+'.build-info.json',iso+'.verification.txt',manager}
assert {p.name for p in d.iterdir()}==expected
for n in expected: assert (d/n).is_file() and not (d/n).is_symlink()
assert 900*1024**2<(d/iso).stat().st_size<4*1024**3
info=json.loads((d/(iso+'.build-info.json')).read_text())
assert info['repository']=='ThorinFutDeChene/Vanwa' and info['branch']==b and info['commit']==c and info['working_tree_dirty'] is False
spec=importlib.util.spec_from_file_location('build_info',root/'scripts/write-build-info.py')
mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
assert info['source_manifest']==mod.manifest(root)
assert info['source_manifest_sha256']==hashlib.sha256(json.dumps(info['source_manifest'],sort_keys=True,separators=(',',':')).encode()).hexdigest()
v=(d/(iso+'.verification.txt')).read_text().splitlines()
assert set(v)=={'VANWA_EMBEDDED_SOURCE_OK='+str(sum(n.startswith('app/') for n in info['source_manifest'])),
                'VANWA_EMBEDDED_COMMIT='+c,'VANWA_EL_TORITO_BIOS_UEFI_OK=1',
                'VANWA_LIVE_IDLE_ACTION_IGNORE=1','VANWA_LIVE_SLEEP_TARGETS_MASKED=1','VANWA_LIVE_DMI_COLLECTOR_OK=1'},v
assert re.fullmatch(r'[0-9a-f]{64}  '+re.escape(iso),(d/(iso+'.sha256')).read_text().strip())
sys.path.insert(0,str(root/'app'));from portable_update import _zip_entries
with zipfile.ZipFile(d/manager) as z:
    assert z.testzip() is None
    _zip_entries(z)
    spec=importlib.util.spec_from_file_location('build_manager',root/'scripts/build-manager.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    for name in module.MODULES:
        assert z.read('Manager/'+name+'.py') == (root/'app'/(name+'.py')).read_bytes(),name
print('VANWA_RELEASE_ASSETS_PRECHECK_OK=1')
PY
(cd "$A"; sha256sum -c "$I.sha256"; sha256sum "$I" "$I.sha256" "$I.build-info.json" "$I.verification.txt" "$M" > SHA256SUMS)
ASSETS=("$A/$I" "$A/$I.sha256" "$A/$I.build-info.json" "$A/$I.verification.txt" "$A/$M" "$A/SHA256SUMS")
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
check_newer() {
 local newer
 newer=$(git ls-remote --refs origin 'refs/tags/v0.1.0-dev*' | awk '$2 ~ /^refs\/tags\/v0\.1\.0-dev[0-9]+$/ {sub(/^.*-dev/,"",$2); if ($2+0>10) print $2}')
 [[ -z "$newer" ]] || { echo 'DEV plus récente détectée : arrêt'; return 1; }
}
check_newer
if [[ -z "$(git ls-remote --refs origin "refs/tags/$T")" ]]; then
 gh auth setup-git
 git -c user.name='Thorinux DEV CI' -c user.email='41898282+github-actions[bot]@users.noreply.github.com' tag -a "$T" "$C" -m 'Vanwa 0.1.0-dev10 P08.6 development prerelease'
 git push origin "refs/tags/$T:refs/tags/$T"
fi
TAG_SHA=$(git ls-remote --refs origin "refs/tags/$T" | awk '{print $1}')
[[ "$TAG_SHA" =~ ^[0-9a-f]{40}$ ]]
[[ "$(gh api "repos/$R/git/tags/$TAG_SHA" --jq '.object.sha')" == "$C" ]]
ID=$(gh api --paginate "repos/$R/releases?per_page=100" --jq ".[] | select(.tag_name==\"$T\") | .id")
if [[ -z "$ID" ]]; then
 ID=$(gh api --method POST "repos/$R/releases" -f tag_name="$T" -f target_commitish="$C" -f name='Vanwa 0.1.0-dev10 — P08.6' -F draft=true -F prerelease=true -f make_latest=false -f body="$(cat docs/P08.6-release-notes.md)" --jq '.id')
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
 check_newer
 gh api --method PATCH "repos/$R/releases/$ID" -F draft=false -F prerelease=true -f make_latest=false --jq '{tag_name,draft,prerelease,html_url}'
fi
check_assets complete
jq -e '.draft==false and .prerelease==true' "$W/release.json" >/dev/null
[[ "$(git ls-remote --refs origin refs/heads/main)" == "$main_before" ]]
[[ "$(gh api --paginate "repos/$R/releases?per_page=100" --jq '.[] | select(.draft==false and .prerelease==false) | .tag_name' | sort)" == "$stable_before" ]]
echo VANWA_DEV10_PUBLICATION_OK=1
jq -r '.html_url, (.assets[] | [.name,.size,.digest] | @tsv)' "$W/release.json"
