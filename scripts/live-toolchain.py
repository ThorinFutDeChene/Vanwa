#!/usr/bin/env python3
"""Record and verify installed erasure tool bytes, package identities and notices.

Read only the nominated root filesystem. No executable from it is run.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import stat

# The existing supported toolset; do not install research-only dependencies.
TOOLS = {
    'hdparm': ('usr/sbin/hdparm',),
    'nvme-cli': ('usr/sbin/nvme',),
    'smartmontools': ('usr/sbin/smartctl',),
    'util-linux': ('usr/bin/lsblk','usr/sbin/blockdev'),
    'nwipe': ('usr/sbin/nwipe',),
}


def regular(root,rel,*,executable=False):
    p=root/rel
    target=p.resolve(strict=True)
    if root not in target.parents or not stat.S_ISREG(target.stat().st_mode):
        raise ValueError(f'not a regular in-root file: {rel}')
    if executable and not target.stat().st_mode&0o111:
        raise ValueError(f'not executable: {rel}')
    return target


def digest(root,rel,*,executable=False):
    p=regular(root,rel,executable=executable)
    with p.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()


def package_status(root):
    # dpkg's status database is deb822. Continuations belong to preceding
    # fields, not another package; required identity/status fields are scalar.
    raw=regular(root,'var/lib/dpkg/status').read_text(encoding='utf-8')
    result={}
    for stanza in raw.split('\n\n'):
        fields={}
        for line in stanza.splitlines():
            if line.startswith((' ','\t')):
                continue
            if not line: continue
            key,sep,value=line.partition(':')
            if not sep or key in fields: raise ValueError('invalid dpkg status stanza')
            fields[key]=value.strip()
        name=fields.get('Package')
        if name not in TOOLS: continue
        if name in result: raise ValueError('ambiguous package identity')
        if fields.get('Status')!='install ok installed' or fields.get('Architecture')!='amd64':
            raise ValueError(f'package not installed on amd64: {name}')
        version=fields.get('Version','')
        if not re.fullmatch(r'[0-9][0-9A-Za-z.+:~\-]*',version):
            raise ValueError(f'package version invalid: {name}')
        result[name]=version
    if set(result)!=set(TOOLS):
        raise ValueError('missing installed erasure tool package')
    return result


def collect(root):
    root=Path(root).resolve(strict=True)
    installed=package_status(root)
    result={}
    for name,paths in TOOLS.items():
        binaries={p:digest(root,p,executable=True) for p in paths}
        # Debian copyright file contains the package's licence/notice
        # information. Retain the actual file in the ISO, not only its digest.
        notice=f'usr/share/doc/{name}/copyright'
        result[name]={'version':installed[name],'architecture':'amd64',
                      'binaries':binaries,'notice':{'path':notice,'sha256':digest(root,notice)}}
    return {'schema':1,'kind':'installed-live-toolchain-evidence','packages':result}


def write(root,output):
    data=collect(root)
    with Path(output).open('x',encoding='utf-8') as f:
        json.dump(data,f,sort_keys=True,indent=2);f.write('\n')
    return data


def verify(root,manifest):
    # Recompute from the extracted image, not the build host or the manifest's
    # untrusted pathname fields. Strict canonical bytes detect duplicate keys.
    expected=(json.dumps(collect(root),sort_keys=True,indent=2)+'\n').encode()
    if Path(manifest).read_bytes()!=expected:
        raise ValueError('toolchain evidence does not match extracted image')
    return hashlib.sha256(expected).hexdigest()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root',type=Path)
    parser.add_argument('manifest',type=Path)
    parser.add_argument('--verify',action='store_true')
    a=parser.parse_args()
    if a.verify:
        print('VANWA_TOOL_MANIFEST_SHA256='+verify(a.root,a.manifest))
        print('VANWA_EXTRACTED_TOOLCHAIN_OK=1')
    else:
        write(a.root,a.manifest)
        print('VANWA_TOOLCHAIN_RECORDED=1')
