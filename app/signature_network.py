"""Temporary NetworkManager profiles for signature transport."""
import json
import secrets
import subprocess
import uuid
from pathlib import Path

def nm(*args):
    return subprocess.check_output(["nmcli", "--wait", "20", *args], text=True, timeout=25).strip()

def devices():
    rows = nm("-t", "--escape", "no", "-f", "DEVICE,TYPE,STATE", "device", "status")
    return [tuple(line.split(":", 2)) for line in rows.splitlines() if line.count(":") >= 2]

def usb_device(name):
    driver = Path("/sys/class/net") / name / "device/driver"
    return driver.resolve().name in {"ipheth", "rndis_host", "cdc_ncm", "cdc_ether"}

def candidates(mode):
    return [name for name, kind, state in devices()
            if state not in {"unmanaged", "unavailable"}
            and ((mode == "Wi-Fi" and kind == "wifi")
                 or (mode == "Ethernet" and kind == "ethernet" and not usb_device(name))
                 or (mode == "USB" and kind == "ethernet" and usb_device(name)))]

def address(name):
    data = json.loads(subprocess.check_output(["ip", "-j", "-4", "addr", "show", "dev", name], timeout=5))
    return next((a["local"] for d in data for a in d.get("addr_info", []) if a.get("scope") == "global"), None)

class SignatureNetwork:
    def __init__(self, mode, interface):
        self.mode = mode
        self.interface = interface
        self.id = str(uuid.uuid4())
        self.created = False
        self.ssid = "Vanwa-" + self.id[:6]
        self.password = secrets.token_hex(8)

    def open(self):
        if self.interface not in candidates(self.mode):
            raise ValueError("Interface incompatible ou indisponible")
        args = ["connection", "add", "type", "wifi" if self.mode == "Wi-Fi" else "ethernet",
                "ifname", self.interface, "con-name", "Vanwa-" + self.id,
                "connection.uuid", self.id, "connection.autoconnect", "no",
                "ipv4.method", "auto" if self.mode == "USB" else "shared",
                "ipv4.never-default", "yes", "ipv6.method", "disabled"]
        if self.mode == "Wi-Fi":
            args += ["ssid", self.ssid, "802-11-wireless.mode", "ap",
                     "wifi-sec.key-mgmt", "wpa-psk", "wifi-sec.psk", self.password]
        if self.mode != "USB":
            args += ["ipv4.addresses", "192.168.50.1/24"]
        nm(*args)
        self.created = True
        nm("connection", "up", "uuid", self.id)
        host = address(self.interface)
        if not host:
            raise ValueError("Aucune adresse IPv4 sur cette interface")
        return host

    def close(self):
        if self.created:
            nm("connection", "delete", "uuid", self.id)
            self.created = False
