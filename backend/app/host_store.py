"""Hosts added from the web UI.

Hosts in config.ini stay read-only. Hosts added in the UI live in
<data_dir>/hosts.json (mode 0600), with Webvirt's own SSH key and known_hosts
next to it, so nothing under the mounted ~/.ssh is ever written.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")
# No leading "-" anywhere: these values end up on an ssh command line.
ADDR_RE = re.compile(r"^(?:[A-Za-z0-9][A-Za-z0-9.-]{0,253}|[0-9A-Fa-f]*:[0-9A-Fa-f:.]+)$")
USER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.@-]{0,63}$")
RESERVED = {"auth", "oidc", "vnc", "hosts", "host_management", "DEFAULT"}
KINDS = ("ssh", "tcp-sasl", "tcp-none", "local")

lock = threading.RLock()


class HostError(ValueError):
    pass


# ---- storage ----------------------------------------------------------------

def _hosts_file(data_dir: str) -> Path:
    return Path(data_dir) / "hosts.json"


def load(data_dir: str) -> Dict[str, Dict[str, Any]]:
    try:
        data = json.loads(_hosts_file(data_dir).read_text())
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        print(f"[hosts] cannot read {_hosts_file(data_dir)}: {e}", flush=True)
        return {}


def _write(path: Path, text: str, mode: int = 0o600) -> None:
    """Atomic write (temp file + rename)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def save(data_dir: str, hosts: Dict[str, Dict[str, Any]]) -> None:
    _write(_hosts_file(data_dir), json.dumps(hosts, indent=2) + "\n")


# ---- the submitted form ------------------------------------------------------

def parse_form(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Validate the add/edit form into the record stored in hosts.json."""
    def text(key: str) -> str:
        return str(payload.get(key) or "").strip()

    name, kind = text("name"), text("kind")
    if not NAME_RE.match(name) or name in RESERVED:
        raise HostError("Name: letters, digits, '.', '_' or '-' (not a reserved word).")
    if kind not in KINDS:
        raise HostError("Choose a connection type.")
    rec: Dict[str, Any] = {"name": name, "kind": kind}
    if kind == "local":
        return rec
    rec["address"] = text("address")
    if not ADDR_RE.match(rec["address"]):
        raise HostError("Enter a valid host name or IP address.")
    try:
        rec["port"] = int(payload.get("port") or (22 if kind == "ssh" else 16509))
    except (TypeError, ValueError):
        raise HostError("Port must be a number.")
    if not 1 <= rec["port"] <= 65535:
        raise HostError("Port must be 1-65535.")
    if kind == "ssh":
        rec["username"] = text("username") or "root"
        if not USER_RE.match(rec["username"]):
            raise HostError("Enter a valid SSH user name.")
    elif kind == "tcp-sasl":
        rec["username"] = text("username")
        rec["password"] = str(payload.get("password") or "")
        if not rec["username"]:
            raise HostError("SASL needs a user name.")
    return rec


def uri_for(rec: Dict[str, Any]) -> str:
    """The libvirt URI shown to the user (without Webvirt's ssh options)."""
    kind = rec["kind"]
    if kind == "local":
        return "qemu:///system"
    addr = f"[{rec['address']}]" if ":" in rec["address"] else rec["address"]
    if kind == "ssh":
        port = "" if rec["port"] == 22 else f":{rec['port']}"
        return f"qemu+ssh://{rec['username']}@{addr}{port}/system"
    port = "" if rec["port"] == 16509 else f":{rec['port']}"
    return f"qemu+tcp://{addr}{port}/system"


def auth_type_for(rec: Dict[str, Any]) -> str:
    return {"ssh": "ssh_key", "tcp-sasl": "sasl"}.get(rec["kind"], "none")


# ---- SSH: key, host keys, wrapper -------------------------------------------

def _run(args: List[str], stdin: Optional[str] = None) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, timeout=20, input=stdin)


def default_key(data_dir: str) -> Path:
    """Webvirt's own ed25519 key, created on first use."""
    key = Path(data_dir) / "keys" / "webvirt"
    with lock:
        if not key.exists():
            key.parent.mkdir(parents=True, exist_ok=True)
            os.chmod(key.parent, 0o700)
            r = _run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "webvirt", "-f", str(key)])
            if r.returncode != 0:
                raise HostError(f"Could not create the SSH key: {r.stderr.strip()}")
    return key


def public_key(data_dir: str) -> str:
    return Path(str(default_key(data_dir)) + ".pub").read_text().strip()


def store_private_key(dest: Path, text: str) -> None:
    """Save an uploaded private key (must be valid and without a passphrase)."""
    text = text.replace("\r\n", "\n").strip() + "\n"
    if len(text) > 20000 or "PRIVATE KEY" not in text:
        raise HostError("That is not a private key.")
    _write(dest, text)
    r = _run(["ssh-keygen", "-y", "-P", "", "-f", str(dest)])
    if r.returncode != 0:
        dest.unlink()
        raise HostError("The private key is invalid or protected by a passphrase.")


def scan_host_keys(address: str, port: int) -> List[Dict[str, str]]:
    """ssh-keyscan the host: [{line, type, fingerprint}]."""
    r = _run(["ssh-keyscan", "-T", "5", "-p", str(port), "--", address])
    out = []
    for line in r.stdout.splitlines():
        if not line or line.startswith("#"):
            continue
        fp = _run(["ssh-keygen", "-l", "-f", "-"], stdin=line + "\n")
        parts = fp.stdout.split()
        if fp.returncode == 0 and len(parts) > 1:
            out.append({"line": line, "type": line.split()[1], "fingerprint": parts[1]})
    if not out:
        raise HostError(f"No SSH host key received from {address}:{port}: unreachable, or it is "
                        "temporarily refusing this client after failed logins (try again shortly).")
    return out


def _token(address: str, port: int) -> str:
    return address if port == 22 else f"[{address}]:{port}"


def known_lines(known_hosts: Path, address: str, port: int) -> List[str]:
    try:
        lines = known_hosts.read_text().splitlines()
    except FileNotFoundError:
        return []
    return [ln for ln in lines if ln.split(" ", 1)[0] == _token(address, port)]


def set_known_lines(known_hosts: Path, address: str, port: int, new: List[str]) -> None:
    try:
        lines = known_hosts.read_text().splitlines()
    except FileNotFoundError:
        lines = []
    keep = [ln for ln in lines if ln and ln.split(" ", 1)[0] != _token(address, port)]
    _write(known_hosts, "".join(ln + "\n" for ln in keep + new))


# libvirt's ssh transport takes no known_hosts option, so it runs this wrapper,
# which uses the known_hosts file next to it.
_WRAPPER = """#!/bin/sh
exec ssh -o UserKnownHostsFile="$(dirname "$0")/known_hosts" -o GlobalKnownHostsFile=/dev/null \\
  -o StrictHostKeyChecking=yes -o BatchMode=yes -o IdentitiesOnly=yes -o ConnectTimeout=8 "$@"
"""


def wrapper(directory: str) -> Path:
    path = Path(directory) / "ssh-webvirt"
    with lock:
        if not path.exists() or path.read_text() != _WRAPPER:
            _write(path, _WRAPPER, 0o700)
    return path


def ssh_options(known_hosts: Path) -> List[str]:
    """The same checks for the VNC tunnel."""
    return ["-o", f"UserKnownHostsFile={known_hosts}", "-o", "GlobalKnownHostsFile=/dev/null",
            "-o", "IdentitiesOnly=yes"]
