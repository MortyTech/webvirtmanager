"""Operating-system list from the libosinfo database (osinfo-db), the same
data virt-manager uses, plus the hardware defaults virt-manager derives
from it (virtinst: guest.py, osdict.py, devices/disk.py, devices/interface.py,
domain/clock.py, domain/features.py).

The database is plain XML under /usr/share/osinfo (Debian package
osinfo-db). It is read once and cached.
"""

from __future__ import annotations

import datetime as dt
import logging
import os
import xml.etree.ElementTree as ET
from functools import lru_cache
from typing import Any, Dict, List, Optional, Set

log = logging.getLogger(__name__)

OSINFO_DIR = os.environ.get("OSINFO_DIR", "/usr/share/osinfo")

# osinfo device IDs used by virtinst/osdict.py
Q35 = "http://qemu.org/chipset/x86/q35"
VIRTIO_DISK = {"http://pcisig.com/pci/1af4/1001", "http://pcisig.com/pci/1af4/1042"}
VIRTIO_NET_LEGACY = "http://pcisig.com/pci/1af4/1000"
VIRTIO_NET_1 = "http://pcisig.com/pci/1af4/1041"
VIRTIO_SCSI = {"http://pcisig.com/pci/1af4/1004", "http://pcisig.com/pci/1af4/1048"}
VIRTIO_BALLOON = {"http://pcisig.com/pci/1af4/1002", "http://pcisig.com/pci/1af4/1045"}
VIRTIO_RNG = {"http://pcisig.com/pci/1af4/1005", "http://pcisig.com/pci/1af4/1044"}
XHCI = "http://pcisig.com/pci/1b36/000d"

WINDOWS_FAMILIES = {"win9x", "winnt", "win16"}
GENERIC_ID = "generic"


def _date(s: Optional[str]) -> Optional[dt.date]:
    try:
        return dt.date.fromisoformat(s) if s else None
    except ValueError:
        return None


@lru_cache(maxsize=1)
def _db() -> Dict[str, Dict[str, Any]]:
    """{os_uri: entry}; empty if the database is not installed."""
    raw: Dict[str, Dict[str, Any]] = {}
    dev_names: Dict[str, str] = {}
    devdir = os.path.join(OSINFO_DIR, "device")
    osdir = os.path.join(OSINFO_DIR, "os")
    for root, _, files in os.walk(devdir):
        for f in files:
            if f.endswith(".xml"):
                try:
                    for d in ET.parse(os.path.join(root, f)).getroot().findall("device"):
                        dev_names[d.get("id")] = (d.findtext("name") or "").strip()
                except ET.ParseError:
                    pass
    for root, _, files in os.walk(osdir):
        for f in files:
            if not f.endswith(".xml"):
                continue
            try:
                doc = ET.parse(os.path.join(root, f)).getroot()
            except ET.ParseError:
                continue
            for o in doc.findall("os"):
                uri = o.get("id")
                if not uri:
                    continue
                e = raw.setdefault(uri, {"uri": uri, "devices": set(), "parents": []})
                short = [s.text.strip() for s in o.findall("short-id") if s.text]
                if short:
                    e["short_id"] = short[0]
                    e["aliases"] = short[1:]
                for k in ("name", "vendor", "family", "distro", "release-status"):
                    v = o.findtext(k)  # direct children only (no xml:lang ones first)
                    for el in o.findall(k):
                        if not el.attrib:  # skip translated copies
                            v = el.text
                            break
                    if v:
                        e[k] = v.strip()
                for k in ("release-date", "eol-date"):
                    if o.findtext(k):
                        e[k] = _date(o.findtext(k).strip())
                for d in o.findall("devices/device"):
                    e["devices"].add(d.get("id"))
                for rel in ("derives-from", "clones"):
                    for p in o.findall(rel):
                        e["parents"].append(p.get("id"))
    # libosinfo inherits device links through derives-from and clones
    cache: Dict[str, Set[str]] = {}

    def devices(uri: str, seen: frozenset = frozenset()) -> Set[str]:
        if uri in cache:
            return cache[uri]
        e = raw.get(uri)
        if not e or uri in seen:
            return set()
        out = set(e["devices"])
        for p in e["parents"]:
            out |= devices(p, seen | {uri})
        cache[uri] = out
        return out

    db: Dict[str, Dict[str, Any]] = {}
    for uri, e in raw.items():
        if "short_id" not in e or "name" not in e:
            continue
        e["all_devices"] = devices(uri)
        e["netmodels"] = {dev_names.get(d, "") for d in e["all_devices"]}
        db[e["short_id"]] = e
    log.info("osinfo: %d operating systems from %s", len(db), OSINFO_DIR)
    return db


def _eol(e: Dict[str, Any], today: dt.date) -> bool:
    """virtinst osdict._get_eol: past eol-date, or released >10 years ago
    when there is no eol-date (rolling releases never are)."""
    if e.get("eol-date"):
        return today > e["eol-date"]
    if e.get("release-status") == "rolling":
        return False
    rel = e.get("release-date")
    if rel:
        return today > rel + dt.timedelta(days=365 * 10)
    return False


def hardware(e: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Defaults virt-manager derives for a new x86 KVM guest (None = generic)."""
    devs: Set[str] = e["all_devices"] if e else set()
    family = (e or {}).get("family", "")
    windows = family in WINDOWS_FAMILIES
    virtio_net = VIRTIO_NET_LEGACY in devs or VIRTIO_NET_1 in devs
    virtio1 = VIRTIO_NET_1 in devs  # osdict.supports_virtio1 (net check)
    # osdict.supports_chipset_q35: q35 device, and not "virtio-net but no virtio1.0"
    q35 = Q35 in devs and not (virtio_net and not virtio1)
    virtio_disk = bool(devs & VIRTIO_DISK)
    # devices/disk.py _default_bus
    bus = "virtio" if virtio_disk else ("sata" if q35 else "ide")
    buses = [bus] + [b for b in (["virtio", "sata", "scsi"] if q35 else ["virtio", "ide", "sata", "scsi"])
                     if b != bus]
    # devices/interface.py default_model
    if virtio_net:
        nic = "virtio"
    elif q35:
        nic = "e1000e"
    else:
        nic = next((m for m in ("e1000", "rtl8139") if m in (e or {}).get("netmodels", set())), "e1000")
    return {
        "machine": "q35" if q35 else "pc",
        "disk_bus": bus,
        "disk_buses": buses,
        "nic": nic,
        "windows": windows,
        # osdict.get_clock
        "clock": "localtime" if windows or family == "solaris" else "utc",
        "virtio_balloon": bool(devs & VIRTIO_BALLOON),
        "virtio_rng": bool(devs & VIRTIO_RNG),
        "usb3": XHCI in devs or q35,
    }


def available() -> bool:
    return bool(_db())


def list_os() -> List[Dict[str, Any]]:
    """Every OS in the database, newest first per vendor, plus 'generic'."""
    today = dt.date.today()
    out = []
    for sid, e in _db().items():
        rel = e.get("release-date")
        out.append({
            "id": sid,
            "name": e["name"],
            "vendor": e.get("vendor", ""),
            "family": e.get("family", ""),
            "release": rel.isoformat() if rel else "",
            "eol": _eol(e, today),
            "aliases": e.get("aliases", []),
            "hw": hardware(e),
        })
    out.sort(key=lambda x: (x["name"].lower()))
    out.append({"id": GENERIC_ID, "name": "Generic or unknown OS (not recommended)", "vendor": "",
                "family": "", "release": "", "eol": False, "aliases": [], "hw": hardware(None)})
    return out


def lookup(short_id: str) -> Optional[Dict[str, Any]]:
    """{'id','uri','name','hw'} for a short-id (or alias), or None."""
    if short_id == GENERIC_ID:
        return {"id": GENERIC_ID, "uri": None, "name": "Generic",
                "hw": hardware(None), "generic": True}
    db = _db()
    e = db.get(short_id) or next((x for x in db.values() if short_id in x.get("aliases", [])), None)
    if not e:
        return None
    return {"id": e["short_id"], "uri": e["uri"], "name": e["name"], "hw": hardware(e), "generic": False}
