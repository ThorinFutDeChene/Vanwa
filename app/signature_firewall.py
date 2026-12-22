"""Scoped firewall access; never disable UFW or remove existing rules."""
import ipaddress
import json
import os
import shutil
import subprocess
import uuid

class SignatureFirewall:
    def __init__(self, host, port):
        self.host = str(ipaddress.IPv4Address(host))
        self.port = int(port)
        self.rule = None
        self.prefix = []
        self.tag = "Vanwa-" + uuid.uuid4().hex

    def run(self, *args):
        return subprocess.check_output(self.prefix + ["ufw", *args],
            env={**os.environ, "LC_ALL": "C"}, text=True, stderr=subprocess.STDOUT, timeout=30)

    def open(self):
        if not shutil.which("ufw") and not os.path.exists("/usr/sbin/ufw"):
            return
        if os.geteuid() != 0:
            if not shutil.which("pkexec"):
                raise RuntimeError("Autorisation administrateur requise pour UFW")
            self.prefix = ["pkexec"]
        status = self.run("status")
        if "Status: inactive" in status:
            return
        if "Status: active" not in status:
            raise RuntimeError("Etat UFW inconnu")
        data = json.loads(subprocess.check_output(["ip","-j","-4","addr","show","up"], timeout=5))
        matches = [(i["ifname"], a["prefixlen"]) for i in data for a in i.get("addr_info", [])
                   if a.get("local") == self.host]
        if len(matches) != 1:
            raise RuntimeError("Interface réseau ambiguë")
        interface, prefix = matches[0]
        network = str(ipaddress.IPv4Network(f"{self.host}/{prefix}", strict=False))
        rule = ["allow","in","on",interface,"from",network,"to",self.host,
                "port",str(self.port),"proto","tcp"]
        output = self.run(*rule,"comment",self.tag)
        if "Skipping" not in output:
            self.rule = rule

    def close(self):
        if self.rule is None:
            return
        # Only delete a rule still carrying our unique ownership comment.
        status = self.run("status","numbered")
        import re
        matches = [re.match(r"^\[\s*(\d+)\]", line) for line in status.splitlines()
                   if "# "+self.tag in line]
        if len(matches) == 1 and matches[0]:
            self.run("--force","delete",*self.rule)
        self.rule = None
