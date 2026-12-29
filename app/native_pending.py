"""Non-secret, durable native operation admission barrier on VANWA_DATA.

The marker is created before any native destructive command. Only a matching
validated successful engine result may remove it. It is not a certificate,
and no recovery password or raw command is stored here.
"""
import hashlib
import json
import os
import re
import stat
from contextlib import contextmanager
from dataclasses import asdict,dataclass
from pathlib import Path

from document_storage import open_directory_chain,verify_directory_identity,unlink_owned_at,sync_directory_fd
from storage_guard import mount_id
from native_methods import ATA_PRIORITY,NVME_PRIORITY

NAME='.vanwa-native-pending'


@dataclass(frozen=True)
class Marker:
    name:str
    identity:tuple[int,int]
    payload:bytes


class NativePendingStore:
    def __init__(self,guard):
        self.guard=guard

    @staticmethod
    def filename(disk):
        # Serial alone deliberately prevents capacity/model/path changes
        # from hiding an outstanding operation. Current admission independently
        # verifies actual topology and uniqueness.
        serial=disk.serial
        if not isinstance(serial,str) or not serial.strip() or serial in ('Non disponible','Sans objet'):
            raise PermissionError('native recovery target identity unavailable')
        return hashlib.sha256(serial.encode('utf-8')).hexdigest()+'.json'

    @contextmanager
    def directory(self,create=False):
        self.guard.check()
        base=Path(self.guard.root).parent
        parent=open_directory_chain(base)
        try:
            if os.fstat(parent).st_dev!=self.guard.identity.device:
                raise PermissionError('native marker volume changed')
            if create:
                try:
                    os.mkdir(NAME,mode=0o700,dir_fd=parent)
                    sync_directory_fd(parent)
                except FileExistsError:
                    pass
            try:
                fd=os.open(NAME,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=parent)
            except FileNotFoundError:
                if create: raise
                verify_directory_identity(base,parent)
                self.guard.check()
                yield None
                return
            try:
                if os.fstat(fd).st_dev!=self.guard.identity.device or mount_id(fd)!=mount_id(parent):
                    raise PermissionError('native marker volume changed')
                verify_directory_identity(base/NAME,fd)
                verify_directory_identity(base,parent)
                self.guard.check()
                yield fd
                verify_directory_identity(base/NAME,fd)
                verify_directory_identity(base,parent)
                self.guard.check()
            finally:
                os.close(fd)
        finally:
            os.close(parent)

    def assert_safe(self,disk):
        name=self.filename(disk)
        with self.directory() as fd:
            if fd is None:return
            # Any suspicious entry is conservatively ambiguous. Known
            # other serials do not block independently identified media.
            with os.scandir(fd) as entries:
                for i,entry in enumerate(entries):
                    if i>=1024 or not re.fullmatch(r'[0-9a-f]{64}\.json',entry.name):
                        raise PermissionError('invalid native marker inventory')
                    if not entry.is_file(follow_symlinks=False):
                        raise PermissionError('unsafe native marker')
                    if entry.name==name:
                        raise PermissionError('unresolved native operation')

    @staticmethod
    def _plan_digest(disk,plan):
        methods=ATA_PRIORITY if disk.kind=='SSD' else NVME_PRIORITY if disk.kind=='NVMe' else ()
        if (plan.method not in methods or plan.serial!=disk.serial or plan.path!=disk.path
                or plan.capacity!=disk.size or plan.major_minor!=disk.major_minor):
            raise PermissionError('native marker plan mismatch')
        return hashlib.sha256(json.dumps(asdict(plan),sort_keys=True,separators=(',',':')).encode()).hexdigest()

    @staticmethod
    def _read(fd,name,identity,size):
        f=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC,dir_fd=fd)
        try:
            info=os.fstat(f)
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink!=1
                    or (info.st_dev,info.st_ino)!=identity or info.st_size!=size):
                raise PermissionError('native marker substituted')
            with os.fdopen(f,'rb',closefd=False) as stream:
                raw=stream.read(size+1)
            if len(raw)!=size:
                raise PermissionError('native marker length changed')
            return raw
        finally:
            os.close(f)

    def begin(self,disk,plan):
        name=self.filename(disk)
        payload=(json.dumps({'schema':1,'state':'pending','technology':disk.kind,
                'method':plan.method,'capacity':disk.size,'plan_sha256':self._plan_digest(disk,plan)},
                sort_keys=True,separators=(',',':'))+'\n').encode()
        with self.directory(create=True) as fd:
            # O_EXCL is the race barrier for the same serial on this key.
            f=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600,dir_fd=fd)
            try:
                info=os.fstat(f);identity=(info.st_dev,info.st_ino)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_dev!=self.guard.identity.device:
                    raise PermissionError('unsafe native marker')
                with os.fdopen(f,'wb',closefd=False) as stream:
                    stream.write(payload);stream.flush();os.fsync(f)
                sync_directory_fd(fd)
                if self._read(fd,name,identity,len(payload))!=payload:
                    raise PermissionError('native marker readback failed')
            finally:
                os.close(f)
            # On every exception, preserve any partial marker; no automatic cleanup.
        return Marker(name,identity,payload)

    def complete(self,disk,plan,marker,result):
        from physical_result import validate
        validate(result)
        if (not result.successful or result.technology!=disk.kind or result.method!=plan.method
                or result.capacity!=disk.size or result.native_return_code!=0
                or marker.name!=self.filename(disk)):
            raise PermissionError('native completion not established')
        if json.loads(marker.payload)['plan_sha256']!=self._plan_digest(disk,plan):
            raise PermissionError('native completion plan mismatch')
        with self.directory() as fd:
            if fd is None or self._read(fd,marker.name,marker.identity,len(marker.payload))!=marker.payload:
                raise PermissionError('native marker changed')
            # This removes only the owned marker, never a journal or certificate.
            if not unlink_owned_at(fd,marker.name,marker.identity):
                raise PermissionError('native marker removal refused')
            sync_directory_fd(fd)
