"""Domain model and non-destructive discovery. No shell command interpolation."""
from dataclasses import dataclass, field
from pathlib import Path
import json, os, subprocess, time, uuid, datetime as dt, stat, struct

from identity import VERSION, REPORT_PREFIX
from boot_protection import identify_protection
def run(*args):
    return subprocess.check_output(args, text=True, timeout=20)
def now():
    return dt.datetime.now().astimezone()
def new_id():
    return f"{REPORT_PREFIX}{now():%Y%m%d}-{uuid.uuid4().hex.upper()}"
def clean(v):
    return str(v or "").strip() or "Non disponible"
def read(path):
    try: return Path(path).read_text().strip()
    except OSError: return ""
def pc_info():
    base = Path("/sys/class/dmi/id")
    from host_identity import read_live_snapshot
    fallback = read_live_snapshot().get('values', {})
    return {k: clean(read(base / f) or fallback.get(f)) for k, f in
            {"Marque":"sys_vendor", "Modèle":"product_name", "N° de série":"product_serial", "UUID système":"product_uuid"}.items()}

@dataclass(frozen=True)
class Disk:
    path: str
    brand: str
    model: str
    serial: str
    size: int
    kind: str
    transport: str
    major_minor: str
    blocked: str = ""
    hints: str = ""
    @property
    def capacity(self):
        return f"{self.size/1e9:,.2f} Go ({self.size:,} octets)".replace(",", " ")
    @property
    def method(self):
        return {"HDD":"Écrasement intégral + lecture de contrôle", "SSD":"ATA Sanitize / Secure Erase (simulation)", "NVMe":"NVMe Sanitize (simulation)"}.get(self.kind,"Méthode non qualifiée")

def flatten(node):
    yield node
    for child in node.get("children", []):
        yield from flatten(child)
def is_usb(node):
    name = node.get("kname") or ""
    try: resolved = str((Path("/sys/class/block") / name).resolve(strict=True))
    except OSError: return False
    return node.get("tran") == "usb" or any(p.startswith("usb") and p[3:].isdigit() for p in Path(resolved).parts)
def inspect_tree(tree, *, live=False):
    protection = identify_protection(
        tree, live=live
    )

    if not protection.allowed:
        raise RuntimeError(
            "Inventaire bloqué : "
            + "; ".join(protection.blockers)
        )

    disks=[]
    for n in tree.get("blockdevices", []):
        if n.get("type") != "disk": continue

        if protection.protects(n.get("maj:min")):
            continue

        all_nodes=list(flatten(n))
        name=n.get("kname") or ""
        usb=is_usb(n)
        reasons=[]
        if usb or n.get("tran")=="usb": reasons.append("USB protégé (recette)")
        if n.get("ro"): reasons.append("Lecture seule")
        if n.get("rm"): reasons.append("Amovible")
        if any(any(m for m in (c.get("mountpoints") or [])) for c in all_nodes): reasons.append("Monté / utilisé")
        if any(c.get("type") not in ("disk","part") for c in all_nodes): reasons.append("RAID/LVM/chiffrement actif")
        for c in all_nodes:
            p=Path("/sys/class/block") / str(c.get("kname") or "") / "holders"
            if p.is_dir() and any(p.iterdir()): reasons.append("Support utilisé"); break
        if not n.get("serial") or not n.get("size"): reasons.append("Identité incomplète")
        if not n.get("maj:min"): reasons.append("Identifiant système absent")
        kind="NVMe" if name.startswith("nvme") else ("HDD" if n.get("rota") is True or n.get("rota")==1 else "SSD" if n.get("rota") is False or n.get("rota")==0 else "Inconnu")
        if kind != "HDD": reasons.append("Commande native non qualifiée")
        if n.get("tran") not in ("sata","ata","sas"): reasons.append("Transport non qualifié")
        hints="; ".join(sorted({str(c.get("fstype")) for c in all_nodes if c.get("fstype")}))
        disks.append(Disk(str(n.get("path")), clean(n.get("vendor")), clean(n.get("model")), clean(n.get("serial")), int(n.get("size") or 0),kind,clean(n.get("tran")),str(n.get("maj:min") or ""),"; ".join(dict.fromkeys(reasons)),hints))
    return disks

def live_environment():
    """Detect live-boot without modifying the system."""
    cmdline = Path("/proc/cmdline").read_text(
        encoding="utf-8"
    )
    return "boot=live" in cmdline.split()


def discover():
    raw = json.loads(run(
        "lsblk",
        "--json",
        "--bytes",
        "--tree",
        "-o",
        "PATH,KNAME,TYPE,SIZE,VENDOR,MODEL,"
        "SERIAL,TRAN,ROTA,RO,RM,MOUNTPOINTS,"
        "MAJ:MIN,FSTYPE,LABEL,PARTLABEL",
    ))

    return inspect_tree(
        raw,
        live=live_environment(),
    )


def visible_fixtures():
    """Keep the protected boot fixture out of the GUI."""
    return [
        disk for disk in fixtures()
        if disk.path != "/dev/demo-usb"
    ]
def fixtures():
    return [Disk("/dev/demo0","Samsung","SSD 980 PRO","DEMO-NVME-01",10**12,"NVMe","nvme","0:1",hints="vfat; ntfs"),
            Disk("/dev/demo1","Seagate","BarraCuda","DEMO-HDD-02",2*10**12,"HDD","sata","0:2",hints="ext4"),
            Disk("/dev/demo2","Crucial","MX500","DEMO-SSD-03",500*10**9,"SSD","sata","0:3"),
            Disk("/dev/demo-usb","Thorinux","Clé de démarrage","DEMO-USB-04",32*10**9,"USB","usb","0:4","Clé USB protégée")]
def simulated(disk, progress):
    if disk.blocked: raise RuntimeError(disk.blocked)
    for i in range(101):
        progress(i, "Effacement simulé" if i < 80 else "Vérification simulée")
        time.sleep(.045)
    return "Simulation uniquement - aucun octet écrit"
def overwrite_verify(stream, size, progress, chunk=4*1024*1024):
    """Generic stream algorithm. Tests use BytesIO / temp files, never block devices."""
    if size <= 0 or chunk <= 0: raise ValueError("Taille invalide")
    zero=b"\0"*chunk
    stream.seek(0)
    done=0
    while done<size:
        n=min(chunk,size-done)
        written=stream.write(zero[:n])
        if written!=n: raise IOError("Écriture partielle")
        done+=n
        progress(50*done/size,"Écrasement")
    stream.flush()
    # Caller may supply regular file or mock; real devices provide fsync.
    try: fd=stream.fileno()
    except (AttributeError, OSError): fd=None
    if fd is not None: os.fsync(fd)
    stream.seek(0)
    done=0
    while done<size:
        n=min(chunk,size-done)
        data=stream.read(n)
        if data!=zero[:n]: raise IOError(f"Contrôle négatif à l’octet {done}")
        done+=n
        progress(50+50*done/size,"Lecture de contrôle")
    return "Écrasement et lecture de contrôle intégrale réussis (espace adressable)"


def hdd_recipe(disk, progress, cancelled=lambda: False):
    """Exercise the full algorithm on a private anonymous regular file only."""
    import tempfile
    if disk.blocked or disk.kind != "HDD": raise RuntimeError("Support non admissible")
    size = 32 * 1024 * 1024
    def checked(p, phase):
        if cancelled(): raise InterruptedError("Recette interrompue")
        progress(p, phase + " (fichier virtuel 32 Mio)")
    with tempfile.TemporaryFile(mode="w+b", buffering=0) as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise RuntimeError("Flux non régulier interdit")
        for _ in range(32): stream.write(os.urandom(1024 * 1024))
        checked(0, "Préparation")
        from hdd_engine import run_hdd, HDDDetail
        result = run_hdd(stream, size, checked, cancelled, 1024 * 1024)
        if result.state == "cancelled":
            raise InterruptedError(result.detail)
        if result.state != "completed":
            raise RuntimeError(result.detail)
        if result.written != size or result.verified != size:
            raise RuntimeError("Recette HDD incomplete")
    return HDDDetail(
        "Recette HDD : 32 Mio virtuels écrasés et relus intégralement ; aucun disque cible écrit"
        f" ; mesures du fichier virtuel : {result.written} octets écrits, "
        f"{result.verified} octets relus, durée {result.elapsed:.3f} s, "
        f"erreurs écriture/synchronisation/lecture : "
        f"{result.write_errors}/{result.sync_errors}/{result.verification_errors}", result
    )
