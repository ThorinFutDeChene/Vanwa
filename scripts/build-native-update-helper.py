#!/usr/bin/env python3
"""Build/check the companion host package as an ordinary user; never install."""
from __future__ import annotations

import argparse
import io
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import subprocess
import tarfile
import tempfile
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "vanwa-native-update-helper"
VERSION = "0.1.0~dev12"
NAME = f"{PACKAGE}_{VERSION}_all.deb"
LIB = "usr/lib/vanwa-native-update-helper"
EXEC = "usr/libexec/vanwa-native-update-helper"
POLICY = "usr/share/polkit-1/actions/org.thorinux.vanwa.native-update.policy"
DOC = f"usr/share/doc/{PACKAGE}"
MODULES = ("native_update_helper.py", "native_iso_apply.py", "native_update_journal.py")
CONTROL = f"""Package: {PACKAGE}
Version: {VERSION}
Architecture: all
Section: admin
Priority: optional
Maintainer: Thorinux Systems
Depends: python3 (>= 3.10), util-linux, udisks2, udev, tar, pkexec, acl
Description: Trusted fixed Vanwa native ISO update helper (development)
 A separately installed host helper for a confirmed Vanwa USB boot-area update.
 No USB installation or data write happens when this package is installed.
"""


def files():
    payload = {f"{LIB}/{name}": (ROOT / "app" / name, 0o644) for name in MODULES}
    payload.update({
        EXEC: (ROOT / "packaging/vanwa-native-update-helper", 0o755),
        POLICY: (ROOT / "packaging/org.thorinux.vanwa.native-update.policy", 0o644),
        f"{DOC}/copyright": (ROOT / "LICENSE", 0o644),
        f"{DOC}/README": (ROOT / "docs/P08.5bis-helper-trust.md", 0o644),
    })
    return payload


def validate_policy(data):
    tree = ET.fromstring(data)
    actions = tree.findall("action")
    assert len(actions) == 1
    action = actions[0]
    assert action.get("id") == "org.thorinux.vanwa.native-update"
    assert {x.tag: x.text for x in action.find("defaults")} == {
        "allow_any": "no", "allow_inactive": "no", "allow_active": "auth_admin",
    }
    assert [(x.get("key"), x.text) for x in action.findall("annotate")] == [
        ("org.freedesktop.policykit.exec.path", "/" + EXEC),
    ]


def tar_members(package, flag):
    raw = subprocess.check_output(["dpkg-deb", flag, str(package)])
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as tar:
        result = {}
        for member in tar:
            name = member.name.removeprefix("./").rstrip("/")
            if name in ("", "."):
                assert member.isdir()
                continue
            assert not PurePosixPath(name).is_absolute() and ".." not in PurePosixPath(name).parts
            assert name not in result, name
            assert member.uid == member.gid == 0, name
            assert member.mode & 0o6022 == 0, name
            assert member.isdir() or member.isfile(), name
            if member.isdir():
                assert member.mode == 0o755, name
                result[name] = (member.mode, None)
            else:
                result[name] = (member.mode, tar.extractfile(member).read())
        return result


def verify(package):
    package = Path(package).resolve(strict=True)
    assert package.name == NAME and package.is_file()
    actual = tar_members(package, "--fsys-tarfile")
    expected = files()
    dirs = {str(parent) for name in expected for parent in PurePosixPath(name).parents if str(parent) != "."}
    assert set(actual) == set(expected) | dirs, sorted(set(actual) ^ (set(expected) | dirs))
    for name in dirs:
        assert actual[name] == (0o755, None)
    for name, (source, mode) in expected.items():
        assert actual[name] == (mode, source.read_bytes()), name
    validate_policy(actual[POLICY][1])
    control = tar_members(package, "--ctrl-tarfile")
    assert set(control) == {"control"}, control.keys()
    assert control["control"] == (0o644, CONTROL.encode()), "Unexpected control or maintainer scripts"
    print("VANWA_HELPER_PACKAGE_EXACT_OK=1")
    return package


def build(output):
    output = Path(output).resolve()
    assert output.name == NAME and not output.exists()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="vanwa-helper-package-", dir=output.parent) as temp:
        staging = Path(temp) / "package"
        staging.mkdir(mode=0o755)
        control = staging / "DEBIAN"
        control.mkdir(mode=0o755)
        (control / "control").write_text(CONTROL, encoding="utf-8")
        (control / "control").chmod(0o644)
        for name, (source, mode) in files().items():
            if not source.is_file() or source.is_symlink():
                raise ValueError(f"Untrusted source: {source}")
            destination = staging / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)
            destination.chmod(mode)
        for p in staging.rglob("*"):
            if p.is_dir():
                p.chmod(0o755)
        env = os.environ.copy()
        env["LC_ALL"] = "C"
        subprocess.run(["dpkg-deb", "--root-owner-group", "--build", str(staging), str(output)],
                       env=env, check=True)
    return verify(output)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("package", type=Path)
    p.add_argument("--verify-only", action="store_true")
    args = p.parse_args()
    print(verify(args.package) if args.verify_only else build(args.package))
