#!/usr/bin/env python3
"""Explicit native Vanwa boot-area update from another Linux system.

Copy this standalone program outside VANWA_DATA and close Manager before use.
The current boot prefix and data partition are backed up to the host before
any block write. Never formats, repartitions or writes past the reserved zone.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import struct
import subprocess
import tempfile
import sys
from contextvars import ContextVar
from native_update_journal import Journal, Cancelled, JournalUnavailable

_OBSERVER=ContextVar("native_update_observer",default=None)

def observed_run(args,**kwargs):
    observer=_OBSERVER.get()
    return observer.command(args,**kwargs) if observer else subprocess.run(args,**kwargs)

def report_bytes(metric):
    observer=_OBSERVER.get()
    return (lambda done,total:observer.progress(metric,done,total)) if observer else (lambda done,total:None)

SECTOR=512
ENTRY=struct.Struct('<B3sB3sII')
VER=re.compile(r'\d{1,4}\.\d{1,4}\.\d{1,4}(?:-dev\.?\d{1,6})?\Z')
HEX=re.compile(r'[0-9a-f]{64}\Z')
def version_key(v):
    if not isinstance(v,str) or not VER.fullmatch(v):raise ValueError('Version invalide')
    base,sep,dev=v.partition('-dev')
    return tuple(map(int,base.split('.')))+(0 if sep else 1,int(dev.lstrip('.') or 0))

def read_json(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size>8192:raise ValueError('Metadonnees invalides')
    data=json.loads(path.read_bytes())
    if not isinstance(data,dict):raise ValueError('Metadonnees invalides')
    return data

def digest(path, metric='SHA-256 ISO'):
    h=hashlib.sha256();progress=report_bytes(metric)
    with Path(path).open('rb') as f:
        total=os.fstat(f.fileno()).st_size;done=0;progress(done,total)
        for b in iter(lambda:f.read(1024**2),b''):
            h.update(b);done+=len(b);progress(done,total)
    return h.hexdigest()

def copy_iso(source,target):
    progress=report_bytes('Copie ISO')
    with source.open('rb') as src,target.open('xb') as dst:
        total=os.fstat(src.fileno()).st_size;done=0;progress(done,total)
        for b in iter(lambda:src.read(1024**2),b''):
            written=dst.write(b)
            if written!=len(b):raise OSError('Copie ISO incomplète')
            done+=written;progress(done,total)
        if done!=total:raise OSError('Taille de copie différente')

def validate(root, ticket_name, *, verify_digest=True):
    """Read-only ticket and geometry validation. Terminal verifies SHA here;
    the graphical helper verifies while copying after privileged busy preflight."""
    if not re.fullmatch(r'Vanwa-v[0-9][0-9.dev-]*-amd64\.ticket\.json',ticket_name):
        raise ValueError('Ticket ISO non canonique')
    state=root/'.vanwa-updates';downloads=state/'downloads'
    for p in (state,downloads,root/'certificat'):
        if p.is_symlink() or not p.is_dir():raise ValueError('Repertoire protege absent')
    marker=root/'.vanwa-recette'
    if marker.is_symlink() or not marker.is_file():raise ValueError('Support Vanwa non prepare')
    meta=read_json(root/'.vanwa-native.json');ticket=read_json(downloads/ticket_name)
    if meta.get('schema')!=1 or meta.get('layout')!='native-mbr' or ticket.get('schema')!=1:
        raise ValueError('Structure native inconnue')
    old,new=meta['iso_version'],ticket['version']
    if ticket['current']!=old or version_key(new)<=version_key(old):
        raise ValueError('Mise a jour ancienne ou ticket obsolete')
    name=f'Vanwa-v{new}-amd64.iso'
    if ticket['name']!=name or ticket_name!=name[:-4]+'.ticket.json':
        raise ValueError('Nom ISO different')
    if not isinstance(meta.get('usb_serial'),str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,128}',meta['usb_serial']):
        raise ValueError('Identite USB invalide')
    size=ticket['size'];start=meta['data_start_sector'];capacity=meta['capacity_bytes'];old_size=meta['iso_bytes']
    if (any(type(n) is not int for n in (size,start,capacity,old_size))
            or not 0<size<=start*SECTOR or not 0<old_size<=start*SECTOR
            or size%SECTOR or old_size%SECTOR or capacity%SECTOR
            or not (0<start<capacity//SECTOR<=0xffffffff)):
        raise ValueError('Zone amorcage insuffisante ou geometrie invalide')
    for key in (ticket['sha256'],meta['iso_sha256']):
        if not isinstance(key,str) or not HEX.fullmatch(key):raise ValueError('SHA-256 invalide')
    observer=_OBSERVER.get()
    if observer:observer.set_context(source_version=old,target_version=new,serial=meta['usb_serial'])
    iso=downloads/name
    if iso.is_symlink() or not iso.is_file() or iso.stat().st_size!=size or (verify_digest and digest(iso)!=ticket['sha256']):
        raise ValueError('ISO stagee non conforme au ticket')
    return meta,ticket,iso

def verify_public_asset(ticket):
    # Re-check GitHub at the privileged-update boundary, before any write.
    from urllib.request import build_opener,HTTPRedirectHandler,Request
    class NoRedirect(HTTPRedirectHandler):
        def redirect_request(self,*args,**kwargs):
            raise ValueError('Redirection du manifeste GitHub refusee')
    url='https://api.github.com/repos/ThorinFutDeChene/Vanwa/releases/tags/v'+ticket['version']
    with build_opener(NoRedirect()).open(Request(url,headers={'User-Agent':'Vanwa-Manager','Accept':'application/vnd.github+json'}),timeout=10) as response:
        raw=response.read(2*1024**2+1)
    if len(raw)>2*1024**2:raise ValueError('Index GitHub trop grand')
    release=json.loads(raw)
    if (release.get('draft') is not False or release.get('tag_name')!='v'+ticket['version']
            or release.get('prerelease') is not (version_key(ticket['version'])[3]==0)):
        raise ValueError('Version GitHub non conforme')
    found=[a for a in release.get('assets',[]) if isinstance(a,dict) and a.get('name')==ticket['name']]
    if len(found)!=1 or found[0].get('state')!='uploaded' or found[0].get('size')!=ticket['size'] or found[0].get('digest')!='sha256:'+ticket['sha256']:
        raise ValueError('Empreinte officielle GitHub differente')

def mbr_entry(mbr,start,total):
    if len(mbr)!=SECTOR or mbr[510:512]!=b'\x55\xaa' or mbr[494:510]!=bytes(16):
        raise ValueError('Table MBR inconnue')
    entry=mbr[478:494];fields=ENTRY.unpack(entry)
    if fields[0]!=0 or fields[2]!=0x0c or fields[4:]!=(start,total-start):
        raise ValueError('Partition de donnees differente')
    return entry

def patch_image(path,entry,start,total):
    if path.is_symlink() or not path.is_file() or path.stat().st_size%SECTOR or path.stat().st_size>start*SECTOR:
        raise ValueError('Image reguliere bornee requise')
    if mbr_entry(bytes(478)+entry+bytes(16)+b'\x55\xaa',start,total)!=entry:
        raise ValueError('Entree de donnees invalide')
    with path.open('r+b') as f:
        m=f.read(SECTOR)
        if m[510:512]!=b'\x55\xaa' or m[478:510]!=bytes(32):
            raise ValueError('Image hybride inattendue')
        p1=ENTRY.unpack_from(m,446);p2=ENTRY.unpack_from(m,462)
        if p1[0]!=0x80 or p2[2]!=0xef or any(not(0<p[4] and 0<p[5] and p[4]+p[5]<=path.stat().st_size//SECTOR) for p in (p1,p2)):
            raise ValueError('Partitions de demarrage hors image')
        f.seek(478);f.write(entry);f.flush();os.fsync(f.fileno())

def normalized_digest(path):
    h=hashlib.sha256();progress=report_bytes('SHA-256 ancien amorçage')
    with path.open('rb') as f:
        total=os.fstat(f.fileno()).st_size;progress(0,total)
        first=f.read(SECTOR)
        if first[510:512]!=b'\x55\xaa':raise ValueError('Ancien amorcage invalide')
        h.update(first[:478]+bytes(16)+first[494:]);done=len(first);progress(done,total)
        for b in iter(lambda:f.read(1024**2),b''):
            h.update(b);done+=len(b);progress(done,total)
    return h.hexdigest()

def run(*args, capture=False):
    return observed_run(args,check=True,text=True,stdout=subprocess.PIPE if capture else None).stdout
def lscol(device,column):
    return run('lsblk','-bdrno',column,str(device),capture=True).strip()

def identify(root,meta):
    raw=json.loads(run('findmnt','--json','--mountpoint',str(root),'--output','SOURCE,FSTYPE,OPTIONS',capture=True))['filesystems']
    if len(raw)!=1 or raw[0]['fstype']!='vfat' or 'rw' not in raw[0]['options'].split(','):
        raise ValueError('VANWA_DATA FAT32 montee requise')
    part=Path(raw[0]['source'])
    parent=lscol(part,'PKNAME')
    if not re.fullmatch(r'sd[a-z]+',parent) or part!=Path('/dev',parent+'3'):raise ValueError('Partition native 3 requise')
    dev=Path('/dev',parent)
    def check():
        if not stat.S_ISBLK(dev.stat().st_mode) or not stat.S_ISBLK(part.stat().st_mode):raise ValueError('Peripherique absent')
        if (lscol(dev,'SERIAL')!=meta['usb_serial'] or lscol(dev,'TRAN')!='usb'
                or lscol(dev,'RO')!='0' or lscol(dev,'RM')!='1' or lscol(dev,'LOG-SEC')!='512'
                or int(lscol(dev,'SIZE'))!=meta['capacity_bytes'] or lscol(part,'PKNAME')!=parent
                or lscol(part,'LABEL')!='VANWA_DATA'):
            raise RuntimeError('Identite USB differente')
        sysroot=Path('/sys/class/block',part.name)
        if int((sysroot/'start').read_text())!=meta['data_start_sector'] or int((sysroot/'size').read_text())!=meta['capacity_bytes']//SECTOR-meta['data_start_sector']:
            raise RuntimeError('Geometrie de donnees differente')
    check()
    return dev,part,check

def _apply(root,ticket_name,journal):
    # All pre-existing validation gates and block-device commands retain their
    # original order. Phase boundaries are evidence, not control decisions.
    with journal.step(1):
        if os.name!='posix' or not Path('/sys/class/block').is_dir() or os.geteuid()==0:
            raise ValueError('Lancer depuis un Linux installe, en utilisateur normal')
        root=Path(root).resolve(strict=True)
        if Path(__file__).resolve().is_relative_to(root) or Path.cwd().resolve().is_relative_to(root):
            raise ValueError('Copier le programme sur le PC et quitter VANWA_DATA avant de lancer')
        meta,ticket,iso=validate(root,ticket_name)
    with journal.step(2):
        verify_public_asset(ticket)
        dev,part,check=identify(root,meta)
        journal.set_context(device=dev.name,boot_reserved_bytes=meta['data_start_sector']*SECTOR)
    with journal.step(3):
        work=Path(tempfile.mkdtemp(prefix='Vanwa-ISO-update-',dir=Path.home()))
        if work.is_relative_to(root):raise ValueError('Sauvegarde externe obligatoire')
        journal.set_context(backup_path=str(work))
        data_used=shutil.disk_usage(root).used
        if shutil.disk_usage(work).free < data_used + meta['iso_bytes'] + ticket['size'] + 256*1024**2:
            raise OSError('Espace insuffisant pour sauvegarder les donnees et les deux ISO')
        print('Cle :',dev,meta['usb_serial'],'Zone de demarrage reservee :',meta['data_start_sector']*SECTOR,flush=True)
        print('Nouvelle ISO :',ticket['version'],'Sauvegarde externe :',work,flush=True)
        if input('Saisir METTRE A JOUR '+meta['usb_serial']+' : ')!='METTRE A JOUR '+meta['usb_serial']:
            raise Cancelled('Mise a jour annulee')
        run('sudo','-v');check()
    new=work/'native-new.img';old=work/'native-old.img';backup=work/'VANWA_DATA.tar'
    with journal.step(4):
        copy_iso(iso,new)
        if digest(new,'SHA-256 copie ISO')!=ticket['sha256']:raise ValueError('Copie ISO alteree')
    with journal.step(5):
        with old.open('xb') as out:
            observed_run(['sudo','dd',f'if={dev}','bs=4M','iflag=count_bytes',f'count={meta["iso_bytes"]}','status=progress'],stdout=out,check=True)
            out.flush();os.fsync(out.fileno())
    with journal.step(6):
        check()
        if old.stat().st_size!=meta['iso_bytes'] or normalized_digest(old)!=meta['iso_sha256']:
            raise ValueError('Amorcage present non conforme a la version enregistree')
        with old.open('rb') as f:entry=mbr_entry(f.read(SECTOR),meta['data_start_sector'],meta['capacity_bytes']//SECTOR)
        patch_image(new,entry,meta['data_start_sector'],meta['capacity_bytes']//SECTOR)
    with journal.step(7):
        run('tar','-C',str(root),'-cf',str(backup),'.')
    with journal.step(8):
        run('tar','-C',str(root),'--compare','-f',str(backup))
        with backup.open('rb') as saved:os.fsync(saved.fileno())
        fd=os.open(work,os.O_RDONLY|os.O_DIRECTORY)
        try:os.fsync(fd)
        finally:os.close(fd)
        journal.set_context(backup_verified=True)
    with journal.step(9):
        check()
        run('sync','-f',str(root))
        for line in run('lsblk','-nrpo','NAME,TYPE',str(dev),capture=True).splitlines():
            p,t=line.split()
            if t=='part' and observed_run(['findmnt','-rn','-S',p],stdout=subprocess.DEVNULL).returncode==0:
                run('udisksctl','unmount','-b',p)
        check()
        if run('lsblk','-nrpo','MOUNTPOINTS',str(dev),capture=True).strip():
            raise ValueError('Des volumes USB sont encore montes')
    with journal.step(10):
        journal.begin_write()
        # Only the bounded native boot image is written; partition 3 remains untouched.
        run('sudo','dd',f'if={new}',f'of={dev}','bs=4M','conv=fsync','status=progress')
    with journal.step(11):
        check()
        run('sudo','cmp','-n',str(ticket['size']),str(new),str(dev))
        journal.set_context(readback_verified=True)
    with journal.step(12):
        run('sudo','blockdev','--rereadpt',str(dev));run('sudo','udevadm','settle')
        check()
        if observed_run(['findmnt','-rn','-S',str(part)],stdout=subprocess.DEVNULL).returncode!=0:
            run('udisksctl','mount','-b',str(part))
        mount=Path(run('findmnt','-rn','-S',str(part),'-o','TARGET',capture=True).strip())
        if mount!=root:raise ValueError('Montage different ; conserver backup et controler')
    with journal.step(13):
        run('tar','-C',str(root),'--compare','-f',str(backup));check()
        journal.set_context(data_verified=True)
    with journal.step(14):
        meta.update(iso_version=ticket['version'],iso_sha256=ticket['sha256'],iso_bytes=ticket['size'])
        meta.pop('boot_commit',None)
        path=root/'.vanwa-native.json'
        with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=root,prefix='.vanwa-native-',delete=False) as out:
            tmp=Path(out.name);json.dump(meta,out,indent=2);out.write('\n');out.flush();os.fsync(out.fileno())
        check();os.replace(tmp,path);run('sync','-f',str(root));check()
    return work


def launch_progress(journal):
    # Independent host process; never wait for the UI or use elevated rights.
    if not os.environ.get('DISPLAY') and not os.environ.get('WAYLAND_DISPLAY'):return
    try:
        subprocess.Popen([sys.executable,str(Path(__file__).with_name('native_update_progress.py')),
                          str(journal.path),'--pid',str(os.getpid())],stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
    except OSError:
        journal.say('Fenêtre de suivi indisponible ; suivi au terminal maintenu.')


def apply(root,ticket_name,*,journal=None,gui=True):
    if os.name!='posix' or os.geteuid()==0:
        raise ValueError('Lancer depuis un Linux installe, en utilisateur normal')
    journal=journal if journal is not None else Journal(root=root)
    token=_OBSERVER.set(journal)
    if gui:launch_progress(journal)
    try:
        work=_apply(root,ticket_name,journal)
    except BaseException as exc:
        status='cancelled' if isinstance(exc,Cancelled) else ('interrupted' if isinstance(exc,(KeyboardInterrupt,EOFError,SystemExit)) else 'failed')
        code=exit_code(exc)
        try:journal.finish(status,code,error=exc)
        finally:
            journal.say(f'RÉSULTAT : {status.upper()} ; phase {journal.phase}/14 ; code {code}.')
            journal.say(f'Écriture engagée : {journal.context["write_started"]}. Sauvegarde : {journal.context.get("backup_path","non créée")}')
            journal.say(f'Journal : {journal.path}. Ne pas relancer ; si écriture engagée, analyser les preuves.')
        raise
    else:
        if not journal.finish('success',0,verified=True):
            raise JournalUnavailable('Contrôles techniques terminés, preuve durable incomplète ; résultat non confirmé')
        journal.say('VANWA_NATIVE_ISO_UPDATE_OK=1')
        journal.say(f'SUCCÈS vérifié : {journal.context["source_version"]} → {journal.context["target_version"]} ; {time_elapsed(journal)} s')
        journal.say(f'Sauvegardes conservees : {work} ; relecture et données vérifiées.')
        journal.say(f'Journal : {journal.path}')
        return work
    finally:_OBSERVER.reset(token)


def time_elapsed(journal):
    import time
    return round(time.monotonic()-journal.start,1)


def exit_code(exc):
    if isinstance(exc,subprocess.CalledProcessError):return exc.returncode if exc.returncode>0 else 128-exc.returncode
    if isinstance(exc,KeyboardInterrupt):return 130
    if isinstance(exc,SystemExit) and isinstance(exc.code,int):return exc.code
    return 1


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('root',type=Path);p.add_argument('ticket');a=p.parse_args()
    try:apply(a.root,a.ticket)
    except BaseException as exc:
        # Preserve the actual failing command's status, rather than a pause or
        # GUI exit code. The original error remains visible in terminal.
        try:print(f'Échec : {exc}',file=sys.stderr,flush=True)
        except OSError:pass
        sys.exit(exit_code(exc))
