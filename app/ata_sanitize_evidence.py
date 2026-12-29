"""Read-only evidence for ATA Sanitize preflight. No native start command.

Security freeze and Sanitize state are observed separately; this module does
not override Security, restricted Sanitize, or any device protection.
"""
from dataclasses import dataclass
import subprocess
from ata_identify_words import read_words, ascii_field
from ssd_preflight_error import SSDPreflightBlocked


@dataclass(frozen=True)
class SanitizeEvidence:
    firmware: str
    capacity: int
    logical_sector_size: int
    feature_word: int
    security_word: int
    state: str


def announced(caps):
    return any((caps.sanitize_supported,caps.block_erase,caps.crypto_scramble,caps.overwrite))


def confirm_raw(words,disk,geometry,caps):
    if len(words)!=256 or any(type(w) is not int or not 0<=w<=0xffff for w in words):
        raise PermissionError('ATA IDENTIFY invalid')
    if (words[0] in (0,0xffff) or words[0]&0x8084 or words[2] in (0x37c8,0x8c73)
        or words[80] in (0,0xffff) or not words[80]&0x7f00
        or words[83]&0xc000!=0x4000 or words[87]&0xc000!=0x4000
        or not words[49]&0x200 or words[217]!=1):
        raise PermissionError('Modern ATA SSD evidence unavailable')
    if (ascii_field(words,10,20)!=' '.join(disk.serial.split()) or
        ascii_field(words,27,47)!=' '.join(disk.model.split())):
        raise PermissionError('ATA identity changed')
    if words[83]&0x400:
        count=sum(words[100+i]<<(i*16) for i in range(4)); valid=0<count<=2**48
    else:
        count=words[60]|words[61]<<16; valid=0<count<=2**28
    if words[106]&0xc000!=0x4000:
        raise PermissionError('ATA geometry unknown')
    logical=2*(words[117]|words[118]<<16) if words[106]&0x1000 else 512
    if (not valid or logical not in (512,4096) or
            (disk.major_minor,count*logical,logical)!=geometry or count*logical!=disk.size):
        raise PermissionError('ATA capacity mismatch')
    features=words[59]
    actual=tuple(bool(features&(1<<i)) for i in (12,15,13,14))
    text=(caps.sanitize_supported,caps.block_erase,caps.crypto_scramble,caps.overwrite)
    if actual!=text or not actual[0] or not any(actual[1:]):
        raise PermissionError('ATA Sanitize method evidence contradictory')
    security=words[128]
    if (not caps.security_known or security==0xffff or bool(words[82]&2)!=bool(security&1)
        or tuple(bool(security&(1<<i)) for i in range(6))!=
        (caps.security_supported,caps.security_enabled,caps.locked,caps.frozen,caps.security_count_expired,caps.enhanced_erase)):
        raise PermissionError('ATA Security evidence contradictory')
    return ascii_field(words,23,27),features&0xfe00,security&0x3f


def collect(fd,disk,geometry,caps,*,runner=subprocess.run,check=None):
    from diagnostic_journal import wire, TRACE_DEPTH, exception_data
    from ata_sanitize import parse_status, SanitizeState
    if not announced(caps):
        raise SSDPreflightBlocked('ATA_SANITIZE_EVIDENCE')
    if check is None:
        from execution_guard import authorize_probe
        from ssd_preflight import verify_path,inspect_descriptor
        def check():
            authorize_probe(disk);verify_path(fd,disk)
            if inspect_descriptor(fd,disk)!=geometry:raise PermissionError('ATA geometry changed')
    def read(option):
        # Only these two read-only requests, no password or firmware action.
        if option not in ('--Istdout','--sanitize-status'):
            raise PermissionError('Read-only ATA evidence required')
        check(); token=TRACE_DEPTH.set(TRACE_DEPTH.get()+1)
        try:
            result=runner(['/usr/sbin/hdparm',option,f'/proc/self/fd/{fd}'],
                pass_fds=(fd,),capture_output=True,text=True,timeout=30,check=False,
                env={'PATH':'/usr/sbin:/usr/bin:/sbin:/bin','LC_ALL':'C'})
        finally: TRACE_DEPTH.reset(token)
        check()
        wire('ata.sanitize.evidence.read', command=option,returncode=result.returncode,
             stdout_length=len(result.stdout),stderr_length=len(result.stderr))
        if result.returncode or result.stderr.strip():raise PermissionError('ATA read evidence unavailable')
        return result.stdout
    try:
        raw=read_words(read('--Istdout'),f'/proc/self/fd/{fd}')
        firmware,features,security=confirm_raw(raw,disk,geometry,caps)
        status=parse_status(read('--sanitize-status'))
        if confirm_raw(read_words(read('--Istdout'),f'/proc/self/fd/{fd}'),disk,geometry,caps)!=(firmware,features,security):
            raise PermissionError('ATA evidence changed')
    except (OSError,ValueError,TypeError,subprocess.SubprocessError) as exc:
        wire('ata.sanitize.evidence.refused','WARNING',exception=exception_data(exc,include_message=False))
        raise SSDPreflightBlocked('ATA_SANITIZE_EVIDENCE') from None
    from model_profiles import journal_advisory
    journal_advisory(disk.model,firmware,disk.transport)
    wire('ata.sanitize.evidence.state',security_frozen=caps.frozen,
         sanitize_state=status.state.value,previous_success=status.previous_success,feature_word=features,
         firmware=firmware,capacity=geometry[1],logical_sector_size=geometry[2])
    if status.state!=SanitizeState.IDLE:
        raise SSDPreflightBlocked('ATA_SANITIZE_NOT_IDLE')
    return SanitizeEvidence(firmware,geometry[1],geometry[2],features,security,status.state.value)
