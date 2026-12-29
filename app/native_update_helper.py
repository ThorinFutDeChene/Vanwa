"""Installed-only, one authenticated Vanwa native ISO update transaction.

This entry must run from the separately installed root-owned package, NEVER
from a portable Manager/USB. No generic command, path or device-write RPC.
"""
import contextlib
import ctypes
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import resource
import select
import shutil
import stat
import struct
import subprocess
import sys
import tarfile
import time

from native_iso_apply import (SECTOR, HEX, VER, version_key, verify_public_asset,
                              mbr_entry, patch_image, normalized_digest, _OBSERVER)

STATE = Path('/var/lib/vanwa-native-update')
ENV = {'PATH':'/usr/sbin:/usr/bin:/sbin:/bin','LANG':'C.UTF-8','LC_ALL':'C.UTF-8'}
BLOCKSEQ = 0x80081280  # Linux BLKGETDISKSEQ, u64
BLKGETSIZE64 = 0x80081272
BLKSSZGET = 0x1268
BLKFLSBUF = 0x1261
BLKRRPART = 0x125f
CHUNK = 4*1024**2
REQUEST_KEYS = frozenset('schema transaction_id root ticket_name serial capacity major_minor diskseq model old_version old_size old_sha256 data_start_sector new_version new_size new_sha256'.split())
FLAGS = ('backup_verified','write_started','readback_verified','data_verified')

class Refused(RuntimeError): pass
class Cancelled(Refused): pass

def require(condition, cause):
    if not condition: raise Refused(cause)

def unique_object(items):
    result={}
    for key,value in items:
        require(key not in result, 'duplicate_field')
        result[key]=value
    return result

def decode_request(data):
    require(isinstance(data,bytes) and len(data)<=8192 and data.endswith(b'\n'), 'request_size')
    try: q=json.loads(data,object_pairs_hook=unique_object)
    except (ValueError,UnicodeError) as exc: raise Refused('request_json') from exc
    require(isinstance(q,dict) and set(q)==REQUEST_KEYS and type(q['schema']) is int and q['schema']==1, 'request_fields')
    for key,pattern in (('transaction_id',r'[0-9a-f]{32}'),('serial',r'[A-Za-z0-9_.-]{1,128}'),('major_minor',r'[0-9]{1,6}:[0-9]{1,6}')):
        require(isinstance(q[key],str) and re.fullmatch(pattern,q[key]),'request_identity')
    for key in ('old_version','new_version'):
        require(isinstance(q[key],str) and VER.fullmatch(q[key]),'request_version')
    require(version_key(q['new_version'])>version_key(q['old_version']),'request_version')
    require(q['ticket_name']==f"Vanwa-v{q['new_version']}-amd64.ticket.json",'request_ticket')
    require(isinstance(q['model'],str) and 0<len(q['model'])<=128 and all(c.isprintable() for c in q['model']),'request_model')
    root=q['root']
    require(isinstance(root,str) and root.startswith(('/run/media/','/media/')) and 1<len(root)<=512 and root.startswith('/') and str(Path(root))==root and '..' not in Path(root).parts and all(c.isprintable() for c in root),'request_root')
    for key in ('old_sha256','new_sha256'):
        require(isinstance(q[key],str) and HEX.fullmatch(q[key]),'request_sha')
    for key in ('capacity','old_size','new_size','data_start_sector','diskseq'):
        require(type(q[key]) is int and q[key]>0,'request_geometry')
    require(q['diskseq']<=0xffffffffffffffff,'request_identity')
    cap,start=q['capacity'],q['data_start_sector']
    require(cap%SECTOR==0 and 0<start<cap//SECTOR<=0xffffffff and all(q[k]%SECTOR==0 and q[k]<=start*SECTOR for k in ('old_size','new_size')),'request_geometry')
    return q

def read_line(fd,limit=8192,timeout=120):
    data=bytearray(); deadline=time.monotonic()+timeout
    while len(data)<=limit:
        remaining=deadline-time.monotonic()
        require(remaining>0 and select.select([fd],[],[],remaining)[0],'input_timeout')
        chunk=os.read(fd,1)
        if not chunk: raise Cancelled('input_closed')
        data.extend(chunk)
        if chunk==b'\n': return bytes(data)
    raise Refused('request_size')

def authorize_write(fd):
    raw=read_line(fd,128)
    try: reply=json.loads(raw,object_pairs_hook=unique_object)
    except (ValueError,UnicodeError) as exc: raise Refused('write_reply') from exc
    if reply=={'action':'cancel'}:raise Cancelled('cancelled')
    require(reply=={'action':'write'},'write_reply')


def sync_volume(fd):
    libc=ctypes.CDLL(None,use_errno=True)
    if libc.syncfs(fd)!=0:raise OSError(ctypes.get_errno(),'volume_sync')

def sync_dir(path):
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
    try:os.fsync(fd)
    finally:os.close(fd)

def root_dir(path,mode=0o700,create=True):
    """All ancestors of root staging must already be root-controlled."""
    path=Path(path)
    for p in reversed(path.parents):
        info=p.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid==0 and not info.st_mode&0o022,'unsafe_state_ancestor')
    if create:
        try:path.mkdir(mode=mode)
        except FileExistsError:pass
    info=path.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid==0 and not info.st_mode&0o027,'unsafe_state_directory')
    return path

def new_transaction(uid,ident):
    base=root_dir(STATE); owners=root_dir(base/str(uid)); locks=root_dir(base/'locks')
    work=owners/ident
    work.mkdir(mode=0o700) # no reuse, resume or overwrite
    sync_dir(owners);sync_dir(base);sync_dir(base.parent)
    # ACL grants only this UID traversal, not listing or backup access.
    for directory in (base,owners,work):
        command(['/usr/bin/setfacl','-m',f'u:{uid}:--x',str(directory)])
    return work,locks

def atomic_proof(work,name,value,uid):
    require(name in ('request.json','result.json'),'proof_name')
    path=work/name;tmp=work/(name+'.tmp')
    with tmp.open('x',encoding='utf-8') as out:
        json.dump(value,out,ensure_ascii=True,separators=(',',':'));out.write('\n');out.flush();os.fsync(out.fileno())
        command(['/usr/bin/setfacl','-m',f'u:{uid}:r--',str(tmp)]);os.fsync(out.fileno())
    require(not path.exists(),'proof_exists');os.rename(tmp,path);sync_dir(work)


class Evidence:
    """Independent durable root journal, mirrored to GUI. No uncontrolled text."""
    def __init__(self,work,out,uid):
        self.work=work;self.uid=uid; self.out=out;self.phase=0;self.flags=dict.fromkeys(FLAGS,False)
        self.out_fd=None
        try:
            candidate=out.fileno()
            if type(candidate) is int and stat.S_ISFIFO(os.fstat(candidate).st_mode):
                os.set_blocking(candidate,False);self.out_fd=candidate
        except (OSError,ValueError,AttributeError):pass
        self.file=(work/'events.jsonl').open('x',encoding='utf-8');self.journal_loss=False;self.pipe_loss=False
        os.fchmod(self.file.fileno(),0o600)
        command(['/usr/bin/setfacl','-m',f'u:{uid}:r--',str(work/'events.jsonl')]);sync_dir(work)
        self.last=0;self.metric=None
    @property
    def loss(self):return self.journal_loss or self.pipe_loss
    def emit(self,event,*,mirror=True,**details):
        record={'schema':1,'event':event,'phase':self.phase,**self.flags,**details}
        line=json.dumps(record,ensure_ascii=True,separators=(',',':'))+'\n'
        try:
            self.file.write(line);self.file.flush()
            if event!='progress':os.fsync(self.file.fileno())
        except OSError:
            self.journal_loss=True
            if not self.flags['write_started']:raise Refused('journal_unavailable')
        if mirror:self.send(record)
        return record
    def send(self,record):
        line=json.dumps(record,ensure_ascii=True,separators=(',',':'))+'\n'
        try:
            if not self.pipe_loss:
                if self.out_fd is not None:
                    raw=line.encode('ascii');require(len(raw)<=4096,'event_bound')
                    if os.write(self.out_fd,raw)!=len(raw):raise OSError('event_short_write')
                else:self.out.write(line);self.out.flush()
        except (OSError,ValueError):
            self.pipe_loss=True
            if not self.flags['write_started']:raise Cancelled('output_closed')
    @contextlib.contextmanager
    def step(self,number):
        require(number==self.phase+1 or (self.phase==0 and number==4),'phase_order')
        self.phase=number;self.emit('phase_start',status='running')
        yield
        self.emit('phase_end',status='success')
    def context(self,**flags):
        require(set(flags)<=set(FLAGS) and all(v is True for v in flags.values()),'flags')
        # Intent durable before any bytes written; if output or journal fails,
        # do not execute the write and conservatively mark intent as uncertain.
        require(not self.loss or self.flags['write_started'],'journal_unavailable')
        self.flags.update(flags);self.emit('context')
        if flags.get('write_started'):require(not self.loss,'journal_unavailable')
    def progress(self,metric,done,total):
        now=time.monotonic()
        if self.metric!=metric or done in (0,total) or now-self.last>=.5:
            self.metric=metric;self.last=now;self.emit('progress',metric=metric,bytes_done=done,bytes_total=total)
    def finalize(self,status,code,cause):
        record=self.emit('result',mirror=False,status=status,code=code,cause=cause,backup_path=str(self.work))
        if self.journal_loss:raise Refused('journal_unavailable')
        # Root recovery requires both exact last journal record and this
        # separately fsynced atomic terminal proof plus matching request.
        atomic_proof(self.work,'result.json',record,self.uid)
        self.send(record)
    def close(self):self.file.close()


def command(args,*,user=None,**kwargs):
    require(args[0] in ('/usr/bin/lsblk','/usr/bin/udisksctl','/usr/bin/udevadm','/usr/bin/tar','/usr/bin/setfacl'),'command')
    if user:
        kwargs.update(user=user.pw_uid,group=user.pw_gid,extra_groups=os.getgrouplist(user.pw_name,user.pw_gid))
    kwargs.setdefault('stdin',subprocess.DEVNULL);kwargs.setdefault('stdout',subprocess.PIPE)
    kwargs.setdefault('stderr',subprocess.DEVNULL)
    return subprocess.run(args,cwd='/',env=ENV,check=True,**kwargs)


def mm(dev):return f'{os.major(dev)}:{os.minor(dev)}'
def ioctl_int(fd,code,fmt):
    return struct.unpack(fmt,fcntl.ioctl(fd,code,bytes(struct.calcsize(fmt))))[0]

def unescape_mount(s):
    return re.sub(r'\\([0-7]{3})',lambda m:chr(int(m.group(1),8)),s)

def mount_rows():
    rows=[]
    for line in Path('/proc/self/mountinfo').read_text().splitlines():
        first,second=line.split(' - ',1);a=first.split();b=second.split()
        rows.append((a[2],unescape_mount(a[3]),unescape_mount(a[4]),a[5].split(','),b[0],unescape_mount(b[1])))
    return rows

# Read-only /proc inspection. No command line, environment, arguments, or
# open path names are retained or sent. PID can be reused: only accept
# observations between identical start-time samples, never act on a PID.
BUSY_MAX_ROWS=10
BUSY_MAX_PIDS=16384
BUSY_MAX_ACCESSES=200000
BUSY_SECONDS=12
BUSY_MAX_SCANS=20
BUSY_WAIT_SECONDS=300
ACCESS_TYPES=('cwd','root','exe','fd','mmap','namespace')

def safe_name(value):
    return re.sub(r'[^A-Za-z0-9_.+ -]', '?', str(value))[:64] or '?'

def proc_identity(base):
    raw=(base/'stat').read_text(errors='replace')
    a=raw.find('(');b=raw.rfind(')')
    fields=raw[b+2:].split()
    if a<0 or b<a or len(fields)<20:raise ValueError('proc_stat')
    return fields[19],fields[0],int(fields[6]),safe_name(raw[a+1:b])

def target_access(path, targets):
    info=path.stat()
    if stat.S_ISBLK(info.st_mode):
        device=mm(info.st_rdev)
        if device in targets:return device
    device=mm(info.st_dev)
    return device if device in targets else None

def inspect_busy(dev, *, proc=Path('/proc')):
    """Return clear only with complete bounded visibility; never trust names.
    Kernel pseudo-processes have no ordinary user file handles. Moving tasks
    are skipped only when demonstrably gone, and every live inaccessible
    process makes a clear result impossible.
    """
    dev.check()
    targets={dev.q['major_minor']:str(dev.dev),**{k:str(v) for k,v in dev.parts.items()}}
    rows=[];uncertain=False;accesses=0;deadline=time.monotonic()+BUSY_SECONDS
    seen_namespaces=set()
    try:
        # The privileged helper's own namespace is already checked by Device.
        seen_namespaces.add((proc/'self'/'ns'/'mnt').stat().st_ino)
        bases=sorted((p for p in proc.iterdir() if p.name.isdigit()),key=lambda p:int(p.name))
    except OSError:return 'unknown',[],True
    if len(bases)>BUSY_MAX_PIDS:return 'unknown',[],True
    def budget():
        nonlocal accesses
        accesses+=1
        if accesses>BUSY_MAX_ACCESSES or time.monotonic()>deadline:raise TimeoutError('scan_bounds')
    for base in bases:
        if accesses>=BUSY_MAX_ACCESSES or time.monotonic()>deadline:
            uncertain=True;break
        try:
            budget();before=proc_identity(base)
        except FileNotFoundError:continue
        except (OSError,ValueError):uncertain=True;continue
        if before[1] in ('Z','X') or before[2]&0x00200000:continue # PF_KTHREAD
        observed={}
        def add(device,access):
            if device in targets:observed.setdefault(device,set()).add(access)
        incomplete=False
        try:
            # UID, not arbitrary name from the target environment.
            # status's file UID is unsuitable for non-dumpable programs;
            # use the real UID explicitly from the kernel field.
            status=(base/'status').read_text(errors='replace')
            uid=int(next(line for line in status.splitlines() if line.startswith('Uid:')).split()[1])
            try:user=safe_name(pwd.getpwuid(uid).pw_name)
            except KeyError:user=str(uid)
            for access in ('cwd','root','exe'):
                budget()
                try:add(target_access(base/access,targets),access)
                except FileNotFoundError:
                    # An executable can legitimately have been unlinked.
                    # If cwd/root vanished while still alive, visibility is
                    # incomplete; never infer clearance.
                    if access!='exe':incomplete=True
            for fd in (base/'fd').iterdir():
                budget()
                try:add(target_access(fd,targets),'fd')
                except FileNotFoundError:pass # descriptor closed in this interval
            # Memory-mapped files can keep a volume busy after fd closure.
            # Only parse numeric device ID; pathname and addresses discarded.
            with (base/'maps').open('rt',errors='replace') as stream:
                for line in stream:
                    budget()
                    fields=line.split(maxsplit=5)
                    if len(fields)<5:raise ValueError('proc_maps')
                    maj,minor=fields[3].split(':')
                    add(f'{int(maj,16)}:{int(minor,16)}','mmap')
            namespace=(base/'ns'/'mnt').stat().st_ino
            if namespace not in seen_namespaces:
                # A different mount namespace could keep a partition mounted
                # even without visible open files. This is a conservative
                # blocker; closing the owning app/namespace is user action.
                with (base/'mountinfo').open('rt',errors='replace') as stream:
                    for line in stream:
                        budget()
                        fields=line.split(maxsplit=4)
                        if len(fields)<4:raise ValueError('proc_mountinfo')
                        add(fields[2],'namespace')
                # Only cache non-blocking namespaces: if busy report all
                # members up to the bounded diagnostic capacity.
                if not any('namespace' in kinds for kinds in observed.values()):
                    seen_namespaces.add(namespace)
        except (OSError,ValueError,StopIteration):
            incomplete=True
        try:
            after=proc_identity(base)
        except FileNotFoundError:continue
        except (OSError,ValueError):uncertain=True;continue
        if (before[0],before[3])!=(after[0],after[3]):
            uncertain=True;continue
        if after[1] in ('Z','X'):continue
        uncertain|=incomplete
        for device,types in sorted(observed.items()):
            if len(rows)>=BUSY_MAX_ROWS:
                uncertain=True;break
            rows.append({'pid':int(base.name),'program':before[3],'uid':uid,'user':user,
                         'partition':targets[device],'access':[a for a in ACCESS_TYPES if a in types]})
        if time.monotonic()>deadline or accesses>BUSY_MAX_ACCESSES:
            uncertain=True;break
    dev.check()
    return ('busy' if rows else 'unknown' if uncertain else 'clear'),rows,uncertain

class BusyGate:
    def __init__(self,dev,e,reply_fd):
        self.dev=dev;self.e=e;self.reply_fd=reply_fd;self.number=0
    def wait(self,stage,*,pause=False,revalidate=None):
        """Once blocked, clear must be explicitly continued, and then rescanned.
        Revalidation happens after user decisions and before the final scan.
        Never grant permission from a previously clean snapshot.
        """
        while True:
            self.number+=1
            require(self.number<=BUSY_MAX_SCANS,'busy_scan_limit')
            status,rows,uncertain=inspect_busy(self.dev)
            waiting=pause or status!='clear'
            self.e.emit('busy_scan',scan_id=self.number,stage=stage,state=status,
                        blockers=rows,incomplete=uncertain,waiting=waiting)
            if not waiting:return
            raw=read_line(self.reply_fd,128,timeout=BUSY_WAIT_SECONDS)
            try:reply=json.loads(raw,object_pairs_hook=unique_object)
            except (ValueError,UnicodeError) as exc:raise Refused('busy_reply') from exc
            require(isinstance(reply,dict) and set(reply)=={'action','scan_id'}
                    and type(reply['scan_id']) is int and reply['scan_id']==self.number,'busy_reply')
            action=reply['action']
            require(action in ('retry','continue','cancel'),'busy_reply')
            require(action!='continue' or status=='clear','busy_reply')
            self.e.emit('busy_decision',scan_id=self.number,stage=stage,action=action)
            if action=='cancel':raise Cancelled('cancelled')
            if action=='continue':
                if revalidate is not None:revalidate()
                pause=False
            else:pause=True

def open_tree(path):
    fd=os.open('/',os.O_RDONLY|os.O_DIRECTORY|os.O_CLOEXEC)
    try:
        for part in Path(path).parts[1:]:
            child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=fd)
            os.close(fd);fd=child
        return fd
    except BaseException:os.close(fd);raise

class Device:
    def __init__(self,q):
        self.q=q; self.root=Path(q['root']);self.fd=None;self.seq=q['diskseq']
        # Only a canonical kernel SCSI USB whole disk can match the confirmed ID.
        link=Path('/sys/dev/block',q['major_minor']).resolve(strict=True)
        require(re.fullmatch(r'sd[a-z]+',link.name),'device_name')
        self.sys=link;self.dev=Path('/dev',link.name);self.part=Path('/dev',link.name+'3')
        self.check()
    def check(self,*,mounted=None,fd=None):
        q=self.q
        require(Path('/sys/dev/block',q['major_minor']).resolve(strict=True)==self.sys,'device_changed')
        disk=self.dev.lstat();part=self.part.lstat()
        require(stat.S_ISBLK(disk.st_mode) and mm(disk.st_rdev)==q['major_minor'] and stat.S_ISBLK(part.st_mode),'device_changed')
        seq=int((self.sys/'diskseq').read_text())
        require(self.seq is None or seq==self.seq,'device_changed')
        cols='NAME,TYPE,MAJ:MIN,SERIAL,MODEL,TRAN,RM,RO,LOG-SEC,SIZE,LABEL,PKNAME'
        raw=json.loads(command(['/usr/bin/lsblk','--json','--bytes','--paths','--output',cols,str(self.dev)]).stdout)
        disks=raw.get('blockdevices',[]);require(len(disks)==1,'disk_inventory')
        d=disks[0]
        require(d['name']==str(self.dev) and d['type']=='disk' and d['maj:min']==q['major_minor'] and str(d['serial'] or '').strip()==q['serial'] and str(d['model'] or '').strip()==q['model'] and d['tran']=='usb' and d['rm'] in (True,1) and d['ro'] in (False,0) and d['log-sec']==SECTOR and d['size']==q['capacity'],'device_identity')
        children=d.get('children',[])
        require({c.get('name') for c in children}=={str(self.dev)+str(n) for n in (1,2,3)} and len(children)==3,'device_partitions')
        self.parts={}
        for c in children:
            require(c['type']=='part' and not c.get('children') and c['pkname']==str(self.dev),'device_holders')
            name=Path(c['name']);s=name.lstat()
            require(stat.S_ISBLK(s.st_mode) and mm(s.st_rdev)==c['maj:min'],'device_changed')
            sp=self.sys/name.name
            require(not any((sp/'holders').iterdir()),'device_holders')
            self.parts[c['maj:min']]=name
            if name==self.part:
                require(c['label']=='VANWA_DATA' and int((sp/'start').read_text())==q['data_start_sector'] and int((sp/'size').read_text())==q['capacity']//SECTOR-q['data_start_sector'],'partition_geometry')
                self.part_mm=c['maj:min']
        require(not any((self.sys/'holders').iterdir()),'device_holders')
        if fd is not None:
            st=os.fstat(fd)
            require(stat.S_ISBLK(st.st_mode) and mm(st.st_rdev)==q['major_minor'] and ioctl_int(fd,BLOCKSEQ,'=Q')==seq and ioctl_int(fd,BLKGETSIZE64,'=Q')==q['capacity'] and ioctl_int(fd,BLKSSZGET,'=I')==SECTOR,'device_fd_changed')
        rows=mount_rows()
        require(all(not Path(r[2]).is_relative_to(self.root) or r[0]==self.part_mm and r[2]==str(self.root) for r in rows),'nested_mount')
        self.mounts=[r for r in rows if r[0] in {q['major_minor'],*self.parts}]
        # A bind mount, system path, duplicate mount or unexpected filesystem
        # excludes this medium; only the data root and optional ISO mount allowed.
        for r in self.mounts:
            require(r[1]=='/' and (r[0]==self.part_mm and r[2]==str(self.root) and r[4]=='vfat' and 'rw' in r[3] or self.parts.get(r[0])==Path(str(self.dev)+'1') and r[4]=='iso9660' and (r[2].startswith('/media/') or r[2].startswith('/run/media/'))),'unexpected_mount')
        require(len(self.mounts)==len({r[0] for r in self.mounts}),'duplicate_mount')
        if mounted is True:require(any(r[0]==self.part_mm for r in self.mounts),'data_unmounted')
        if mounted is False:require(not self.mounts,'volume_busy')
    def open_root(self):
        self.check(mounted=True)
        fd=open_tree(self.root)
        try:
            require(mm(os.fstat(fd).st_dev)==self.part_mm,'mount_changed')
            self.check(mounted=True)
            return fd
        except BaseException:os.close(fd);raise
    def open_disk(self,writable=False):
        self.check(mounted=False if writable else None)
        fd=os.open(self.dev,(os.O_RDWR|os.O_EXCL if writable else os.O_RDONLY)|os.O_NOFOLLOW|os.O_CLOEXEC)
        try:self.check(mounted=False if writable else None,fd=fd);return fd
        except BaseException:os.close(fd);raise
    def unmount(self,user,evidence=None):
        self.check(mounted=True)
        for row in self.mounts:
            self.check();name=self.parts[row[0]]
            if evidence is not None:evidence.emit('unmount_attempt',partition=str(name))
            try:
                command(['/usr/bin/udisksctl','unmount','--no-user-interaction','-b',str(name)],user=user,timeout=30)
            except subprocess.CalledProcessError as exc:
                if evidence is not None:evidence.emit('unmount_result',partition=str(name),returncode=exc.returncode)
                raise
            except subprocess.TimeoutExpired:
                if evidence is not None:evidence.emit('unmount_result',partition=str(name),returncode=124)
                raise
            else:
                if evidence is not None:evidence.emit('unmount_result',partition=str(name),returncode=0)
        self.check(mounted=False)
    def mount(self,user):
        self.check()
        if not any(r[0]==self.part_mm for r in self.mounts):
            command(['/usr/bin/udisksctl','mount','--no-user-interaction','-b',str(self.part)],user=user)
        self.check(mounted=True)


def open_source(rootfd,parts,*,directory=False):
    fd=os.dup(rootfd); rootdev=os.fstat(rootfd).st_dev
    try:
        for i,name in enumerate(parts):
            require(name not in ('','.','..') and '/' not in name,'source_name')
            mode=os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK
            if i<len(parts)-1 or directory:mode|=os.O_DIRECTORY
            child=os.open(name,mode,dir_fd=fd);os.close(fd);fd=child
            st=os.fstat(fd)
            require(st.st_dev==rootdev and (stat.S_ISDIR(st.st_mode) if i<len(parts)-1 or directory else stat.S_ISREG(st.st_mode)),'source_type')
        return fd
    except BaseException:os.close(fd);raise

def read_json_fd(rootfd,parts):
    fd=open_source(rootfd,parts)
    with os.fdopen(fd,'rb') as f:
        data=f.read(8193)
    require(len(data)<=8192,'metadata_size')
    try:value=json.loads(data,object_pairs_hook=unique_object)
    except (ValueError,UnicodeError) as exc:raise Refused('metadata_json') from exc
    require(isinstance(value,dict),'metadata_json');return value

def metadata(rootfd,q):
    for dirs in (('certificat',),('.vanwa-updates','downloads')):os.close(open_source(rootfd,dirs,directory=True))
    os.close(open_source(rootfd,('.vanwa-recette',)))
    meta=read_json_fd(rootfd,('.vanwa-native.json',))
    ticket=read_json_fd(rootfd,('.vanwa-updates','downloads',q['ticket_name']))
    require(meta.get('schema')==1 and meta.get('layout')=='native-mbr' and ticket.get('schema')==1,'metadata_schema')
    require(all(meta.get(m)==q[k] and type(meta.get(m)) is type(q[k]) for m,k in (('iso_version','old_version'),('iso_bytes','old_size'),('iso_sha256','old_sha256'),('usb_serial','serial'),('capacity_bytes','capacity'),('data_start_sector','data_start_sector'))),'metadata_changed')
    expected={'schema':1,'current':q['old_version'],'version':q['new_version'],'size':q['new_size'],'sha256':q['new_sha256'],'name':f"Vanwa-v{q['new_version']}-amd64.iso"}
    require(ticket==expected and type(ticket['size']) is int and type(ticket['schema']) is int,'ticket_changed')
    return meta,ticket


def full_write(fd,data,offset):
    view=memoryview(data)
    while view:
        n=os.pwrite(fd,view,offset)
        require(0<n<=len(view) and n%SECTOR==0,'short_write')
        view=view[n:];offset+=n

def exact_read(fd,n,offset):
    data=bytearray()
    while len(data)<n:
        b=os.pread(fd,n-len(data),offset+len(data))
        require(bool(b),'short_read');data.extend(b)
    return bytes(data)

def save_prefix(fd,path,n,evidence):
    with path.open('xb') as f:
        for pos in range(0,n,CHUNK):
            b=exact_read(fd,min(CHUNK,n-pos),pos);require(f.write(b)==len(b),'backup_write')
            evidence.progress('Lecture ancien amorçage',pos+len(b),n)
        f.flush();os.fsync(f.fileno())

def compare_prefix(fd,path,n,evidence,metric):
    with path.open('rb') as f:
        for pos in range(0,n,CHUNK):
            b=f.read(min(CHUNK,n-pos));require(len(b)==min(CHUNK,n-pos) and exact_read(fd,len(b),pos)==b,'readback_mismatch')
            evidence.progress(metric,pos+len(b),n)
        require(not f.read(1),'image_size')

def copy_verified_iso(rootfd,ticket,new,evidence):
    fd=open_source(rootfd,('.vanwa-updates','downloads',ticket['name']))
    with os.fdopen(fd,'rb') as src,new.open('xb') as dst:
        n=ticket['size'];require(os.fstat(src.fileno()).st_size==n,'image_size')
        h=hashlib.sha256();done=0
        while done<n:
            b=src.read(min(CHUNK,n-done));require(bool(b),'image_size');h.update(b)
            require(dst.write(b)==len(b),'image_copy');done+=len(b);evidence.progress('Copie ISO',done,n)
        require(not src.read(1) and h.hexdigest()==ticket['sha256'],'image_sha')
        dst.flush();os.fsync(dst.fileno())

def tar_data(rootfd,backup,user,*,compare=False,evidence=None):
    """Unprivileged GNU tar; measure actual output size or shared input offset.
    Tar padding/header size is unknown during creation. A comparison's
    archive offset is not a declaration that all corresponding data passed.
    The fixed tar exit and subsequent exact inventory remain mandatory.
    """
    opts=['/usr/bin/tar','-C',f'/proc/self/fd/{rootfd}']
    mode='rb' if compare else 'xb'
    metric='Lecture archive pour comparaison' if compare else 'Sauvegarde données (archive)'
    with backup.open(mode) as f:
        total=os.fstat(f.fileno()).st_size if compare else None
        def count():
            return os.lseek(f.fileno(),0,os.SEEK_CUR) if compare else os.fstat(f.fileno()).st_size
        def report(done,amount,finished):
            if evidence is not None:evidence.emit('archive_progress',metric=metric,bytes_done=done,bytes_total=amount,finished=finished)
        # Exact child and fixed argv; no shell and no interpretation of tar
        # names by the privileged parent. Tar always remains ordinary user.
        argv=opts+(['--compare','--file=-'] if compare else ['--create','--one-file-system','--file=-','.'])
        report(0,total,False)
        proc=subprocess.Popen(argv,cwd='/',env=ENV,user=user.pw_uid,group=user.pw_gid,
                              extra_groups=os.getgrouplist(user.pw_name,user.pw_gid),pass_fds=(rootfd,),
                              stdin=f if compare else subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL if compare else f,stderr=subprocess.DEVNULL)
        try:
            last=0
            while proc.poll() is None:
                time.sleep(.5)
                current=count()
                require(current>=last and (total is None or current<=total),'archive_counter')
                if current!=last:
                    report(current,total,False);last=current
            require(proc.returncode==0,'archive_compare' if compare else 'archive_create')
            if not compare:f.flush();os.fsync(f.fileno())
            current=count()
            require(current>=last and (total is None or current<=total),'archive_counter')
            report(current,total if compare else current,True)
        except BaseException:
            # This exact child is owned by this transaction; never signal any
            # process from the blocker list. No spinning orphan keeps data open.
            if proc.poll() is None:
                proc.terminate()
                try:proc.wait(timeout=5)
                except subprocess.TimeoutExpired:proc.kill();proc.wait()
            raise

# Exact tree membership in addition to the GNU tar content/metadata comparison.
# Limit resources (200,000 entries, 128 directory levels) and never log
# paths or contents. Both scanners run as the authenticated ordinary user.
MAX_ENTRIES=200_000
MAX_DEPTH=128
MAX_INVENTORY_BYTES=64*1024**2

def inventory_hash(rows):
    require(len(rows)<=MAX_ENTRIES,'inventory_bound')
    h=hashlib.sha256();total=0
    for path,kind in sorted(rows.items()):
        total+=len(path);require(total<=MAX_INVENTORY_BYTES,'inventory_bound')
        h.update(struct.pack('>I',len(path)));h.update(path);h.update(kind)
    return len(rows),h.hexdigest()

def add_member(rows,name,kind):
    require(name not in rows and len(rows)<MAX_ENTRIES and len(name)<=4096,'inventory_member')
    rows[name]=kind

def tree_inventory(rootfd):
    rootdev=os.fstat(rootfd).st_dev;rows={b'.':b'd'};total=1
    def walk(fd,prefix,depth):
        nonlocal total
        require(depth<=MAX_DEPTH,'inventory_bound')
        with os.scandir(fd) as entries:
            for entry in entries:
                kind=entry.stat(follow_symlinks=False)
                require(kind.st_dev==rootdev,'nested_mount')
                name=prefix+os.fsencode(entry.name)
                total+=len(name);require(total<=MAX_INVENTORY_BYTES,'inventory_bound')
                if stat.S_ISDIR(kind.st_mode):
                    add_member(rows,name,b'd')
                    child=os.open(entry.name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=fd)
                    try:
                        st=os.fstat(child);require((st.st_dev,st.st_ino)==(kind.st_dev,kind.st_ino),'inventory_changed');walk(child,name+b'/',depth+1)
                    finally:os.close(child)
                else:
                    require(stat.S_ISREG(kind.st_mode),'inventory_type');add_member(rows,name,b'f')
    walk(rootfd,b'./',0);return inventory_hash(rows)

def archive_inventory(archivefd):
    rows={};total=0
    with os.fdopen(os.dup(archivefd),'rb') as src,tarfile.open(fileobj=src,mode='r:') as t:
        for member in t:
            name=os.fsencode(member.name)
            if name==b'.' or name==b'./':name=b'.'
            else:
                require(name.startswith(b'./') and all(part not in (b'',b'..',b'.') for part in name[2:].split(b'/')),'inventory_member')
            require(member.isdir() or member.isreg(),'inventory_type')
            total+=len(name);require(total<=MAX_INVENTORY_BYTES,'inventory_bound')
            add_member(rows,name,b'd' if member.isdir() else b'f')
    require(rows.get(b'.')==b'd','inventory_root')
    return inventory_hash(rows)

def drop_user(user,keep):
    # fork must not leave the root journal, lock, stdin/stdout or other
    # privileged descriptors available to the ordinary-user child.
    for name in os.listdir('/proc/self/fd'):
        fd=int(name)
        if fd not in keep:
            try:os.close(fd)
            except OSError:pass
    os.setgroups(os.getgrouplist(user.pw_name,user.pw_gid));os.setgid(user.pw_gid);os.setuid(user.pw_uid)

def checked_inventory(fd,scanner,user):
    r,w=os.pipe();child=os.fork()
    if child==0:
        try:
            drop_user(user,{w,fd});resource.setrlimit(resource.RLIMIT_AS,(512*1024**2,512*1024**2));count,digest=scanner(fd)
            os.write(w,f'{count}:{digest}\n'.encode('ascii'))
        except BaseException:os._exit(1)
        os._exit(0)
    os.close(w)
    try:
        raw=b''
        while len(raw)<=96:
            chunk=os.read(r,97-len(raw))
            if not chunk:break
            raw+=chunk
    finally:os.close(r)
    _,status=os.waitpid(child,0)
    require(os.WIFEXITED(status) and os.WEXITSTATUS(status)==0 and re.fullmatch(rb'[0-9]{1,7}:[0-9a-f]{64}\n',raw),'inventory_refused')
    count,digest=raw.rstrip().split(b':');return int(count),digest.decode('ascii')

def compare_inventory(rootfd,backup,user):
    with backup.open('rb') as f:
        archive=checked_inventory(f.fileno(),archive_inventory,user)
    require(archive==checked_inventory(rootfd,tree_inventory,user),'inventory_changed')


def set_metadata(rootfd,meta,q,user):
    # Only the unprivileged caller can write the fixed metadata on FAT32.
    child=os.fork()
    if child==0:
        try:
            drop_user(user,{rootfd})
            info=read_json_fd(rootfd,('.vanwa-native.json',));require(info==meta,'metadata_changed')
            info.update(iso_version=q['new_version'],iso_sha256=q['new_sha256'],iso_bytes=q['new_size']);info.pop('boot_commit',None)
            tmp='.vanwa-native-'+q['transaction_id']
            fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600,dir_fd=rootfd)
            with os.fdopen(fd,'w',encoding='utf8') as f:
                json.dump(info,f,indent=2);f.write('\n');f.flush();os.fsync(f.fileno())
            os.rename(tmp,'.vanwa-native.json',src_dir_fd=rootfd,dst_dir_fd=rootfd);os.fsync(rootfd);sync_volume(rootfd)
        except BaseException:os._exit(1)
        os._exit(0)
    _,status=os.waitpid(child,0);require(os.WIFEXITED(status) and os.WEXITSTATUS(status)==0,'metadata_update')


def transaction(q,user,work,locks,e,reply_fd):
    key=hashlib.sha256(f"{q['serial']}:{q['capacity']}".encode()).hexdigest()
    lockfd=os.open(locks/key,os.O_CREAT|os.O_NOFOLLOW|os.O_RDWR|os.O_CLOEXEC,0o600)
    dev=None;mounted=True;fd=None
    try:
        require(stat.S_ISREG(os.fstat(lockfd).st_mode) and os.fstat(lockfd).st_uid==0,'lock_file')
        try:fcntl.flock(lockfd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError as exc:raise Refused('update_busy') from exc
        dev=Device(q);gate=BusyGate(dev,e,reply_fd)
        # Do not keep a descriptor to the data volume while inspecting it.
        gate.wait('before_backup')
        rootfd=dev.open_root()
        try:
            require(mm(work.stat().st_dev) not in {q['major_minor'],*dev.parts},'backup_not_external')
            meta,ticket=metadata(rootfd,q)
            verify_public_asset(ticket)
            # The existing prefix must also be an official Vanwa asset, not a
            # user-invented hash permitting an update of arbitrary removable media.
            verify_public_asset({'version':q['old_version'],'name':f"Vanwa-v{q['old_version']}-amd64.iso",'size':q['old_size'],'sha256':q['old_sha256']})
            used=shutil.disk_usage(dev.root).used
            require(shutil.disk_usage(work).free>=used+q['old_size']+q['new_size']+256*1024**2,'space_insufficient')
            new=work/'native-new.img';old=work/'native-old.img';backup=work/'VANWA_DATA.tar'
            with e.step(4):copy_verified_iso(rootfd,ticket,new,e)
            with e.step(5):
                fd=dev.open_disk()
                try:save_prefix(fd,old,q['old_size'],e);dev.check(fd=fd,mounted=True)
                finally:os.close(fd);fd=None
            with e.step(6):
                token=_OBSERVER.set(e)
                try:require(old.stat().st_size==q['old_size'] and normalized_digest(old)==q['old_sha256'],'old_image_sha')
                finally:_OBSERVER.reset(token)
                with old.open('rb') as f:entry=mbr_entry(f.read(SECTOR),q['data_start_sector'],q['capacity']//SECTOR)
                patch_image(new,entry,q['data_start_sector'],q['capacity']//SECTOR)
            with e.step(7):dev.check(mounted=True);tar_data(rootfd,backup,user,evidence=e)
            with e.step(8):
                tar_data(rootfd,backup,user,compare=True,evidence=e);compare_inventory(rootfd,backup,user);sync_dir(work);dev.check(mounted=True);e.context(backup_verified=True)
            with e.step(9):
                require(metadata(rootfd,q)==(meta,ticket),'metadata_changed');sync_volume(rootfd)
                os.close(rootfd);rootfd=None
                def revalidate():
                    # Preserve the existing archive only if every entry and
                    # byte still matches; otherwise fail before any write.
                    checkfd=dev.open_root()
                    try:
                        require(metadata(checkfd,q)==(meta,ticket),'metadata_changed')
                        tar_data(checkfd,backup,user,compare=True,evidence=e)
                        compare_inventory(checkfd,backup,user)
                        sync_volume(checkfd);dev.check(mounted=True)
                    finally:os.close(checkfd)
                gate.wait('before_unmount',revalidate=revalidate)
                for attempt in range(3):
                    mounted=False
                    try:
                        dev.unmount(user,e)
                    except (subprocess.CalledProcessError,subprocess.TimeoutExpired,Refused) as exc:
                        if isinstance(exc,Refused) and str(exc)!='volume_busy':raise
                        # A late race or unexpected daemon refusal may have
                        # partially unmounted the USB. Do not retry blindly.
                        dev.mount(user);mounted=True
                        if attempt==2:raise Refused('unmount_retry_limit')
                        gate.wait('before_unmount',pause=True,revalidate=revalidate)
                    else:break
                fd=dev.open_disk(writable=True)
                compare_prefix(fd,old,q['old_size'],e,'Contrôle ancien amorçage exclusif')
                dev.check(mounted=False,fd=fd)
            e.emit('ready');authorize_write(reply_fd)
        finally:
            if rootfd is not None:os.close(rootfd)
        try:
            # Exclusive descriptor acquired and old prefix checked before ready.
            dev.check(mounted=False,fd=fd)
            with e.step(10):
                e.context(write_started=True)
                with new.open('rb') as f:
                    n=q['new_size']
                    for pos in range(0,n,CHUNK):
                        b=f.read(min(CHUNK,n-pos));require(len(b)==min(CHUNK,n-pos),'image_size')
                        full_write(fd,b,pos);e.progress('Écriture ISO',pos+len(b),n)
                    require(not f.read(1),'image_size')
                os.fsync(fd);fcntl.ioctl(fd,BLKFLSBUF)
            with e.step(11):
                dev.check(mounted=False,fd=fd);compare_prefix(fd,new,q['new_size'],e,'Relecture ISO');e.context(readback_verified=True)
            with e.step(12):
                dev.check(mounted=False,fd=fd);fcntl.ioctl(fd,BLKRRPART);os.close(fd);fd=None
                command(['/usr/bin/udevadm','settle','--timeout=30']);dev.mount(user);mounted=True
        finally:
            if fd is not None:os.close(fd);fd=None
        rootfd=dev.open_root()
        try:
            with e.step(13):tar_data(rootfd,backup,user,compare=True,evidence=e);compare_inventory(rootfd,backup,user);dev.check(mounted=True);e.context(data_verified=True)
            with e.step(14):
                require(metadata(rootfd,q)==(meta,ticket),'metadata_changed');set_metadata(rootfd,meta,q,user);dev.check(mounted=True)
                current=read_json_fd(rootfd,('.vanwa-native.json',))
                require((current.get('iso_version'),current.get('iso_bytes'),current.get('iso_sha256'))==(q['new_version'],q['new_size'],q['new_sha256']),'metadata_update')
        finally:os.close(rootfd)
    finally:
        if fd is not None:os.close(fd)
        try:
            if dev is not None and not mounted and not e.flags['write_started']:
                try:dev.mount(user)
                except Exception as exc:raise Refused('remount_failed') from exc
        finally:os.close(lockfd)


def main():
    # pkexec supplies PKEXEC_UID. Do not retain caller environment, proxies,
    # PYTHONPATH, locale, shell or cwd; helper's launcher uses system Python -I.
    ident=os.environ.get('PKEXEC_UID','')
    os.environ.clear();os.environ.update(ENV);os.umask(0o077);os.chdir('/')
    if os.geteuid()!=0 or not re.fullmatch(r'[1-9][0-9]{0,9}',ident) or len(sys.argv)!=1:return 1
    e=None;work=None;status='failed';code=1;cause='internal_refusal'
    try:
        user=pwd.getpwuid(int(ident));require(user.pw_uid!=0,'caller')
        print(json.dumps({'schema':1,'event':'authenticated'},separators=(',',':')),flush=True)
        q=decode_request(read_line(0));work,locks=new_transaction(user.pw_uid,q['transaction_id'])
        e=Evidence(work,sys.stdout,user.pw_uid)
        atomic_proof(work,'request.json',q,user.pw_uid)
        transaction(q,user,work,locks,e,0)
        require(all(e.flags.values()) and e.phase==14 and not e.journal_loss,'journal_unavailable')
        status='success';code=0;cause='verified'
    except Cancelled as exc:status='cancelled';code=2;cause=str(exc)
    except Refused as exc:cause=str(exc)
    except (KeyboardInterrupt,SystemExit):status='interrupted';code=3;cause='interrupted'
    except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError):cause='operation_failed'
    finally:
        if e is not None:
            if e.flags['write_started'] and status=='cancelled':status='interrupted';code=3
            try:e.finalize(status,code,cause)
            except (Refused,OSError,subprocess.SubprocessError):
                code=1
                # Never mirror a success whose independent proof failed.
                try:e.send({'schema':1,'event':'result','phase':e.phase,**e.flags,'status':'failed','code':1,'cause':'journal_unavailable','backup_path':str(work)})
                except Refused:pass
            if e.journal_loss:code=1
            e.close()
        else:
            try:print(json.dumps({'schema':1,'event':'result','phase':0,'status':status,'code':code,'cause':cause,'backup_path':str(work or ''),**dict.fromkeys(FLAGS,False)}),flush=True)
            except OSError:pass
    return code

if __name__=='__main__':raise SystemExit(main())
