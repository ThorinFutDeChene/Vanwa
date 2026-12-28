"""Pack the already qualified combined payload into the public update format."""
import argparse
import importlib.util
import pathlib
import shutil
import stat
import sys
import zipfile

ROOT=pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'app'))
from portable_update import _zip_entries

def compare_text(a,b):
    return a.read_bytes().replace(b'\r\n',b'\n') == b.read_bytes().replace(b'\r\n',b'\n')

def pack(payload, out):
    payload=payload.resolve(strict=True)
    spec=importlib.util.spec_from_file_location('build_manager',ROOT/'scripts/build-manager.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    allowed={'Manager','Runtime','LICENSE','NOTICE','Vanwa-Manager-Linux.sh','Vanwa-Manager-Windows.cmd','certificat'}
    assert set(p.name for p in payload.iterdir())<=allowed,'Unexpected root payload'
    assert all(not p.is_symlink() for p in payload.rglob('*')),'Payload symlink forbidden'
    for name in module.MODULES:
        assert (payload/'Manager'/(name+'.py')).read_bytes()==(ROOT/'app'/(name+'.py')).read_bytes(),name
    assert compare_text(payload/'Manager/Vanwa-Manager.py',ROOT/'packaging/Vanwa-Manager.py')
    for name in ('Vanwa-Manager-Linux.sh','Vanwa-Manager-Windows.cmd'):
        assert compare_text(payload/name,ROOT/'packaging'/name),name
    assert compare_text(payload/'Manager/requirements-manager.txt',ROOT/'packaging/requirements-manager.txt')
    for name in ('LICENSE','NOTICE'):
        assert compare_text(payload/name,ROOT/name),name
    expected={p.relative_to(ROOT/'app/assets'):p.read_bytes() for p in (ROOT/'app/assets').rglob('*') if p.is_file()}
    actual={p.relative_to(payload/'Manager/assets'):p.read_bytes() for p in (payload/'Manager/assets').rglob('*') if p.is_file()}
    assert actual==expected,'Assets differ'
    assert (payload/'Runtime/Windows/python.exe').is_file()
    assert list((payload/'Runtime/Linux/wheels').glob('*.whl')),'Offline wheelhouse missing'
    c=payload/'certificat'
    assert not c.exists() or (c.is_dir() and not any(c.iterdir())),'User files forbidden'
    # pip bytecode is generated, not part of the portable source. The qualified
    # source/runtime files stay intact; no reports or configuration are packed.
    for p in sorted(payload.rglob('__pycache__'),key=lambda p:len(p.parts),reverse=True):
        if p.is_dir():shutil.rmtree(p)
    with zipfile.ZipFile(out,'x',zipfile.ZIP_DEFLATED,compresslevel=9) as z:
        for p in sorted(payload.rglob('*')):
            n=p.relative_to(payload).as_posix()
            assert not p.is_symlink() and '__pycache__' not in p.parts
            info=zipfile.ZipInfo(n+('/' if p.is_dir() else ''),(2026,12,28,0,0,0))
            info.create_system=3
            info.external_attr=(p.stat().st_mode&0xffff)<<16
            if p.is_dir(): z.writestr(info,b'')
            else:
                assert stat.S_ISREG(p.stat().st_mode)
                z.writestr(info,p.read_bytes(),compress_type=zipfile.ZIP_DEFLATED,compresslevel=9)
    with zipfile.ZipFile(out) as z:
        assert z.testzip() is None
        _zip_entries(z)
    print('VANWA_DEV_MANAGER_ARCHIVE_OK=1')

if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__);a.add_argument('payload',type=pathlib.Path);a.add_argument('archive',type=pathlib.Path);x=a.parse_args();pack(x.payload,x.archive)
