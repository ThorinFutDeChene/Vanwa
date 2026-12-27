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

def digest(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for b in iter(lambda:f.read(1024**2),b''):h.update(b)
    return h.hexdigest()

def validate(root, ticket_name):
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
    iso=downloads/name
    if iso.is_symlink() or not iso.is_file() or iso.stat().st_size!=size or digest(iso)!=ticket['sha256']:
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
    h=hashlib.sha256()
    with path.open('rb') as f:
        first=f.read(SECTOR)
        if first[510:512]!=b'\x55\xaa':raise ValueError('Ancien amorcage invalide')
        h.update(first[:478]+bytes(16)+first[494:])
        for b in iter(lambda:f.read(1024**2),b''):h.update(b)
    return h.hexdigest()

def run(*args, capture=False):
    return subprocess.run(args,check=True,text=True,stdout=subprocess.PIPE if capture else None).stdout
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

def apply(root,ticket_name):
    if os.name!='posix' or not Path('/sys/class/block').is_dir() or os.geteuid()==0:
        raise ValueError('Lancer depuis un Linux installe, en utilisateur normal')
    root=Path(root).resolve(strict=True)
    # This file itself must have been copied to the host, not executed from removable media.
    if Path(__file__).resolve().is_relative_to(root) or Path.cwd().resolve().is_relative_to(root):
        raise ValueError('Copier le programme sur le PC et quitter VANWA_DATA avant de lancer')
    meta,ticket,iso=validate(root,ticket_name)
    verify_public_asset(ticket)
    dev,part,check=identify(root,meta)
    work=Path(tempfile.mkdtemp(prefix='Vanwa-ISO-update-',dir=Path.home()))
    if work.is_relative_to(root):raise ValueError('Sauvegarde externe obligatoire')
    data_used=shutil.disk_usage(root).used
    if shutil.disk_usage(work).free < data_used + meta['iso_bytes'] + ticket['size'] + 256*1024**2:
        raise OSError('Espace insuffisant pour sauvegarder les donnees et les deux ISO')
    print('Cle :',dev,meta['usb_serial'],'Zone de demarrage reservee :',meta['data_start_sector']*SECTOR,flush=True)
    print('Nouvelle ISO :',ticket['version'],'Sauvegarde externe :',work,flush=True)
    if input('Saisir METTRE A JOUR '+meta['usb_serial']+' : ')!='METTRE A JOUR '+meta['usb_serial']:
        raise RuntimeError('Mise a jour annulee')
    run('sudo','-v');check()
    new=work/'native-new.img';old=work/'native-old.img';backup=work/'VANWA_DATA.tar'
    shutil.copyfile(iso,new)
    if digest(new)!=ticket['sha256']:raise ValueError('Copie ISO alteree')
    # Read-only backup of the existing native boot prefix, with exact verification.
    with old.open('xb') as out:
        subprocess.run(['sudo','dd',f'if={dev}','bs=4M','iflag=count_bytes',f'count={meta["iso_bytes"]}','status=progress'],stdout=out,check=True)
        out.flush();os.fsync(out.fileno())
    check()
    if old.stat().st_size!=meta['iso_bytes'] or normalized_digest(old)!=meta['iso_sha256']:
        raise ValueError('Amorcage present non conforme a la version enregistree')
    with old.open('rb') as f:entry=mbr_entry(f.read(SECTOR),meta['data_start_sector'],meta['capacity_bytes']//SECTOR)
    patch_image(new,entry,meta['data_start_sector'],meta['capacity_bytes']//SECTOR)
    # No data deletion. Archive all of VANWA_DATA externally; exact comparison.
    run('tar','-C',str(root),'-cf',str(backup),'.')
    run('tar','-C',str(root),'--compare','-f',str(backup))
    with backup.open('rb') as saved:os.fsync(saved.fileno())
    fd=os.open(work,os.O_RDONLY|os.O_DIRECTORY)
    try:os.fsync(fd)
    finally:os.close(fd)
    check()
    run('sync','-f',str(root))
    for line in run('lsblk','-nrpo','NAME,TYPE',str(dev),capture=True).splitlines():
        p,t=line.split()
        if t=='part' and subprocess.run(['findmnt','-rn','-S',p],stdout=subprocess.DEVNULL).returncode==0:
            run('udisksctl','unmount','-b',p)
    check()
    if run('lsblk','-nrpo','MOUNTPOINTS',str(dev),capture=True).strip():
        raise ValueError('Des volumes USB sont encore montes')
    # Only the bounded native boot image is written; partition 3 remains untouched.
    run('sudo','dd',f'if={new}',f'of={dev}','bs=4M','conv=fsync','status=progress')
    check()
    run('sudo','cmp','-n',str(ticket['size']),str(new),str(dev))
    run('sudo','blockdev','--rereadpt',str(dev));run('sudo','udevadm','settle')
    check()
    if subprocess.run(['findmnt','-rn','-S',str(part)],stdout=subprocess.DEVNULL).returncode!=0:
        run('udisksctl','mount','-b',str(part))
    mount=Path(run('findmnt','-rn','-S',str(part),'-o','TARGET',capture=True).strip())
    if mount!=root:raise ValueError('Montage different ; conserver backup et controler')
    run('tar','-C',str(root),'--compare','-f',str(backup));check()
    meta.update(iso_version=ticket['version'],iso_sha256=ticket['sha256'],iso_bytes=ticket['size'])
    meta.pop('boot_commit',None)
    path=root/'.vanwa-native.json'
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=root,prefix='.vanwa-native-',delete=False) as out:
        tmp=Path(out.name);json.dump(meta,out,indent=2);out.write('\n');out.flush();os.fsync(out.fileno())
    check();os.replace(tmp,path);run('sync','-f',str(root));check()
    print('VANWA_NATIVE_ISO_UPDATE_OK=1')
    print('Sauvegardes conservees :',work)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('root',type=Path);p.add_argument('ticket');a=p.parse_args()
    apply(a.root,a.ticket)
