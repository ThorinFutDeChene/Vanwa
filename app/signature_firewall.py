"""One explicitly authorized, bounded UFW session."""
import ipaddress
import os
import select
import shutil
import subprocess

# Isolated interpreter: no imports from the writable application directory.
_HELPER = r'''
import ipaddress, json, os, re, select, subprocess, sys, uuid
host = str(ipaddress.IPv4Address(sys.argv[1]))
port = int(sys.argv[2])
if port != 8767 or os.geteuid() != 0:
    raise SystemExit("Invalid firewall session")
env = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"}
def run(*args):
    return subprocess.check_output(["/usr/sbin/ufw", *args], env=env,
        text=True, stderr=subprocess.STDOUT, timeout=30)
tag = "Vanwa-" + uuid.uuid4().hex
rule = None
try:
    status = run("status")
    if "Status: inactive" in status:
        print("READY", flush=True)
    elif "Status: active" in status:
        data = json.loads(subprocess.check_output(
            ["/usr/sbin/ip","-j","-4","addr","show","up"], env=env, timeout=5))
        matches = [(i["ifname"], a["prefixlen"]) for i in data
                   for a in i.get("addr_info", []) if a.get("local") == host]
        if len(matches) != 1:
            raise RuntimeError("Interface reseau ambigue")
        interface, prefix = matches[0]
        network = str(ipaddress.IPv4Network(f"{host}/{prefix}", strict=False))
        candidate = ["allow","in","on",interface,"from",network,"to",host,
                     "port",str(port),"proto","tcp"]
        output = run(*candidate,"comment",tag)
        if "Skipping" not in output:
            rule = candidate
        print("READY", flush=True)
    else:
        raise RuntimeError("Etat UFW inconnu")
    # EOF on application exit, or bounded lifetime even if it hangs.
    select.select([sys.stdin], [], [], 900)
finally:
    if rule is not None:
        status = run("status","numbered")
        owned = [line for line in status.splitlines()
                 if line.rstrip().endswith("# "+tag)]
        if len(owned) == 1:
            run("--force","delete",*rule)
        elif owned:
            raise RuntimeError("Regle UFW ambigue")
'''

class SignatureFirewall:
    def __init__(self, host, port):
        self.host = str(ipaddress.IPv4Address(host))
        self.port = int(port)
        self.process = None

    def open(self):
        if not os.path.exists("/usr/sbin/ufw"):
            return
        prefix = []
        if os.geteuid() != 0:
            if not shutil.which("pkexec"):
                raise RuntimeError("Autorisation administrateur requise pour UFW")
            prefix = ["pkexec"]
        self.process = subprocess.Popen(
            prefix + ["/usr/bin/python3", "-I", "-c", _HELPER, self.host, str(self.port)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True)
        ready, _, _ = select.select([self.process.stdout], [], [], 120)
        if not ready or self.process.stdout.readline().strip() != "READY":
            raise RuntimeError("Autorisation UFW refusee ou indisponible")

    def close(self):
        process = self.process
        if process is None:
            return
        self.process = None
        process.stdin.close()
        try:
            code = process.wait(timeout=70)
            if code:
                raise RuntimeError("Gestion UFW en echec : "+process.stdout.read().strip())
        finally:
            process.stdout.close()
