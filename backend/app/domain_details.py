"""
Turn a libvirt domain XML into grouped, readable details (like virt-manager's
"Details" view): overview, firmware/boot, CPU, memory, disks, NICs, and the
other devices.

Pure XML parsing — no libvirt calls here, so it can be tested on any XML.
Passwords are never returned (graphics passwd attributes are skipped).
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional

_KIB = {"b": 1 / 1024, "bytes": 1 / 1024, "k": 1, "kib": 1, "kb": 1000 / 1024,
        "m": 1024, "mib": 1024, "mb": 1000 ** 2 / 1024,
        "g": 1024 ** 2, "gib": 1024 ** 2, "gb": 1000 ** 3 / 1024,
        "t": 1024 ** 3, "tib": 1024 ** 3, "tb": 1000 ** 4 / 1024}


def _text(el: Optional[ET.Element], path: str = "") -> str:
    node = el.find(path) if (el is not None and path) else el
    return (node.text or "").strip() if node is not None else ""


def _attr(el: Optional[ET.Element], path: str, name: str) -> str:
    if el is None:
        return ""
    node = el.find(path) if path else el
    return (node.get(name) or "") if node is not None else ""


def _kib(el: Optional[ET.Element]) -> int:
    """A <memory unit='..'>N</memory> style element in KiB."""
    if el is None or not (el.text or "").strip():
        return 0
    unit = (el.get("unit") or "KiB").lower()
    try:
        return int(int(el.text.strip()) * _KIB.get(unit, 1))
    except ValueError:
        return 0


def _int(v: str) -> Optional[int]:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _boot_order(dev: ET.Element) -> Optional[int]:
    return _int(_attr(dev, "boot", "order"))


def _pci_address(dev: ET.Element) -> str:
    a = dev.find("address") if dev is not None else None
    if a is None:
        return ""
    if a.get("type") in ("pci", None) and a.get("slot"):
        try:
            return "{:04x}:{:02x}:{:02x}.{:x}".format(
                int(a.get("domain", "0"), 0), int(a.get("bus", "0"), 0),
                int(a.get("slot", "0"), 0), int(a.get("function", "0"), 0),
            )
        except ValueError:
            return ""
    if a.get("type") == "drive":
        return f"drive {a.get('controller', '0')}:{a.get('bus', '0')}:{a.get('unit', '0')}"
    return a.get("type") or ""


def _disk_source(src: Optional[ET.Element], dtype: str) -> str:
    if src is None:
        return ""
    if dtype == "file":
        return src.get("file", "")
    if dtype == "block":
        return src.get("dev", "")
    if dtype == "dir":
        return src.get("dir", "")
    if dtype == "volume":
        return f"{src.get('pool', '')}/{src.get('volume', '')}"
    if dtype == "network":
        name = src.get("name", "")
        proto = src.get("protocol", "")
        hosts = [f"{h.get('name', '')}{':' + h.get('port') if h.get('port') else ''}" for h in src.findall("host")]
        return f"{proto}://{','.join(hosts)}/{name}" if hosts else f"{proto}:{name}"
    return ""


def parse_disks(devices: Optional[ET.Element]) -> List[Dict[str, Any]]:
    out = []
    if devices is None:
        return out
    for d in devices.findall("disk"):
        dtype = d.get("type", "")
        drv = d.find("driver")
        out.append({
            "target": _attr(d, "target", "dev"),
            "bus": _attr(d, "target", "bus"),
            "device": d.get("device", "disk"),          # disk | cdrom | floppy | lun
            "type": dtype,                               # file | block | network | volume | dir
            "source": _disk_source(d.find("source"), dtype),
            "format": drv.get("type", "") if drv is not None else "",
            "cache": drv.get("cache", "") if drv is not None else "",
            "io": drv.get("io", "") if drv is not None else "",
            "discard": drv.get("discard", "") if drv is not None else "",
            "readonly": d.find("readonly") is not None,
            "shareable": d.find("shareable") is not None,
            "serial": _text(d, "serial"),
            "boot_order": _boot_order(d),
            "address": _pci_address(d),
        })
    return out


def parse_nics(devices: Optional[ET.Element]) -> List[Dict[str, Any]]:
    out = []
    if devices is None:
        return out
    for i in devices.findall("interface"):
        itype = i.get("type", "")
        src = i.find("source")
        source = ""
        if src is not None:
            source = (src.get("network") or src.get("bridge") or src.get("dev")
                      or src.get("address") or "")
            if itype == "direct" and src.get("mode"):
                source = f"{source} ({src.get('mode')})"
        vport = i.find("virtualport")
        out.append({
            "mac": _attr(i, "mac", "address"),
            "type": itype,                               # network | bridge | direct | hostdev | user | vhostuser
            "source": source,
            "model": _attr(i, "model", "type"),
            "target": _attr(i, "target", "dev"),
            "link": _attr(i, "link", "state") or "up",
            "mtu": _int(_attr(i, "mtu", "size")),
            "vlan": [t.get("id", "") for t in i.findall("vlan/tag")],
            "virtualport": vport.get("type", "") if vport is not None else "",
            "boot_order": _boot_order(i),
            "address": _pci_address(i),
            "ips": [],                                   # filled from the running VM, if possible
        })
    return out


def _other_devices(devices: Optional[ET.Element]) -> Dict[str, List[Dict[str, Any]]]:
    """Graphics, video, sound, input, controllers, serial/console, channels, ..."""
    g: Dict[str, List[Dict[str, Any]]] = {}
    if devices is None:
        return g

    def add(cat: str, item: Dict[str, Any]) -> None:
        g.setdefault(cat, []).append({k: v for k, v in item.items() if v not in ("", None, [])})

    for e in devices.findall("graphics"):
        add("graphics", {
            "type": e.get("type", ""),
            "port": e.get("port", ""),
            "autoport": e.get("autoport", ""),
            "listen": e.get("listen") or _attr(e, "listen", "address"),
            "password": "set" if e.get("passwd") is not None else "",
        })
    for e in devices.findall("video"):
        m = e.find("model")
        add("video", {
            "model": m.get("type", "") if m is not None else "",
            "vram_kib": _int(m.get("vram", "")) if m is not None else None,
            "heads": m.get("heads", "") if m is not None else "",
        })
    for e in devices.findall("sound"):
        add("sound", {"model": e.get("model", "")})
    for e in devices.findall("input"):
        add("input", {"type": e.get("type", ""), "bus": e.get("bus", "")})
    for e in devices.findall("controller"):
        add("controllers", {"type": e.get("type", ""), "index": e.get("index", ""), "model": e.get("model", "")})
    for tag in ("serial", "console", "parallel"):
        for e in devices.findall(tag):
            add("serial", {
                "kind": tag,
                "type": e.get("type", ""),
                "target": _attr(e, "target", "type") or _attr(e, "target", "port"),
                "path": _attr(e, "source", "path") or e.get("tty", ""),
            })
    for e in devices.findall("channel"):
        add("channels", {
            "type": e.get("type", ""),
            "name": _attr(e, "target", "name"),
            "state": _attr(e, "target", "state"),
        })
    for e in devices.findall("hostdev"):
        a = e.find("source/address")
        addr = ""
        if a is not None and a.get("slot"):
            addr = _pci_address(e.find("source"))
        elif a is not None:
            addr = f"USB bus {a.get('bus', '')} device {a.get('device', '')}"
        else:
            v, pr = e.find("source/vendor"), e.find("source/product")
            if v is not None and pr is not None:
                addr = f"USB {v.get('id', '')}:{pr.get('id', '')}"
        add("hostdev", {"type": e.get("type", ""), "mode": e.get("mode", ""), "source": addr})
    for e in devices.findall("filesystem"):
        add("filesystems", {
            "type": e.get("type", ""),
            "source": _attr(e, "source", "dir") or _attr(e, "source", "name"),
            "target": _attr(e, "target", "dir"),
            "driver": _attr(e, "driver", "type"),
        })
    for e in devices.findall("rng"):
        add("rng", {"model": e.get("model", ""), "backend": _text(e, "backend")})
    for e in devices.findall("tpm"):
        add("tpm", {"model": e.get("model", ""), "backend": _attr(e, "backend", "type"),
                    "version": _attr(e, "backend", "version")})
    for e in devices.findall("watchdog"):
        add("watchdog", {"model": e.get("model", ""), "action": e.get("action", "")})
    for e in devices.findall("memballoon"):
        add("memballoon", {"model": e.get("model", "")})
    for e in devices.findall("redirdev"):
        add("usb redirection", {"bus": e.get("bus", ""), "type": e.get("type", "")})
    return g


def parse_domain(xml: str) -> Dict[str, Any]:
    root = ET.fromstring(xml)
    os_el = root.find("os")
    devices = root.find("devices")

    machine = _attr(os_el, "type", "machine")
    chipset = "Q35" if "q35" in machine else ("i440FX" if ("i440fx" in machine or machine.startswith("pc-i440")
                                                          or machine == "pc") else "")

    # ---- firmware ----
    loader = os_el.find("loader") if os_el is not None else None
    fw_attr = os_el.get("firmware", "") if os_el is not None else ""
    is_uefi = fw_attr == "efi" or (loader is not None and (loader.get("type") == "pflash"
                                                          or "OVMF" in (loader.text or "")
                                                          or "edk2" in (loader.text or "")))
    secure = ""
    if loader is not None and loader.get("secure"):
        secure = loader.get("secure", "")
    for f in (os_el.findall("firmware/feature") if os_el is not None else []):
        if f.get("name") == "secure-boot":
            secure = f.get("enabled", "")

    # ---- boot order: per-device <boot order=N> wins over <os><boot dev=..> ----
    per_device = []
    for d in (devices.findall("disk") if devices is not None else []):
        o = _boot_order(d)
        if o is not None:
            per_device.append((o, f"{d.get('device', 'disk')} {_attr(d, 'target', 'dev')}"))
    for i in (devices.findall("interface") if devices is not None else []):
        o = _boot_order(i)
        if o is not None:
            per_device.append((o, f"network {_attr(i, 'mac', 'address')}"))
    for h in (devices.findall("hostdev") if devices is not None else []):
        o = _boot_order(h)
        if o is not None:
            per_device.append((o, "host device"))
    if per_device:
        boot_order = [name for _, name in sorted(per_device)]
        boot_source = "per-device"
    else:
        names = {"hd": "hard disk", "cdrom": "CD-ROM", "network": "network (PXE)", "fd": "floppy"}
        boot_order = [names.get(b.get("dev", ""), b.get("dev", ""))
                      for b in (os_el.findall("boot") if os_el is not None else [])]
        boot_source = "os"

    # ---- cpu ----
    cpu = root.find("cpu")
    vcpu_el = root.find("vcpu")
    topo = cpu.find("topology") if cpu is not None else None

    # ---- memory ----
    mb = root.find("memoryBacking")

    meta_title = _text(root, "title")
    meta_desc = _text(root, "description")

    return {
        "overview": {
            "name": _text(root, "name"),
            "uuid": _text(root, "uuid"),
            "title": meta_title,
            "description": meta_desc,
            "hypervisor": root.get("type", ""),
            "arch": _attr(os_el, "type", "arch"),
            "os_type": _text(os_el, "type"),
            "machine": machine,
            "chipset": chipset,
            "emulator": _text(devices, "emulator"),
        },
        "firmware": {
            "type": "UEFI" if is_uefi else ("BIOS" if _text(os_el, "type") == "hvm" else ""),
            "loader": _text(loader) if loader is not None else "",
            "nvram": _text(os_el, "nvram"),
            "secure_boot": secure,
        },
        "boot": {
            "order": boot_order,
            "source": boot_source,
            "menu": _attr(os_el, "bootmenu", "enable"),
            "kernel": _text(os_el, "kernel"),
            "on_poweroff": _text(root, "on_poweroff"),
            "on_reboot": _text(root, "on_reboot"),
            "on_crash": _text(root, "on_crash"),
        },
        "cpu": {
            "vcpus": _int(_text(vcpu_el)) or 0,
            "current": _int(vcpu_el.get("current", "")) if vcpu_el is not None else None,
            "placement": vcpu_el.get("placement", "") if vcpu_el is not None else "",
            "mode": cpu.get("mode", "") if cpu is not None else "",
            "model": _text(cpu, "model") if cpu is not None else "",
            "sockets": _int(topo.get("sockets", "")) if topo is not None else None,
            "dies": _int(topo.get("dies", "")) if topo is not None else None,
            "cores": _int(topo.get("cores", "")) if topo is not None else None,
            "threads": _int(topo.get("threads", "")) if topo is not None else None,
            "pinned": root.find("cputune/vcpupin") is not None,
            "numa_cells": len(cpu.findall("numa/cell")) if cpu is not None else 0,
        },
        "memory": {
            "max_kib": _kib(root.find("memory")),
            "current_kib": _kib(root.find("currentMemory")),
            "hugepages": mb is not None and mb.find("hugepages") is not None,
            "shared": mb is not None and _attr(mb, "access", "mode") == "shared",
        },
        "features": [f.tag for f in root.find("features")] if root.find("features") is not None else [],
        "clock": _attr(root, "clock", "offset"),
        "disks": parse_disks(devices),
        "nics": parse_nics(devices),
        "devices": _other_devices(devices),
    }
