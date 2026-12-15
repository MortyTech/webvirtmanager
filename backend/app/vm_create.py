"""
New-VM wizard backend (virt-manager's "Create a new virtual machine").

- host_resources(): what the wizard can offer for a host — exactly the host's
  storage pools and libvirt networks (virsh pool-list / net-list), UEFI
  availability and architecture. Nothing else is suggested.
- pool_volumes(): volumes in a pool (to pick an ISO or an existing disk).
- build_domain_xml(): the domain XML for a wizard spec (also used for preview).
- create_vm(): optionally creates the disk volume, defines the domain, and
  starts it; a volume it created is removed again if the define fails.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional, Tuple

from . import libvirt_api as lv
from . import osinfo

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")
FILE_POOL_TYPES = {"dir", "fs", "netfs"}  # volumes are plain files with an extension


# Hyper-V enlightenments virt-manager turns on for Windows guests
# (virtinst/domain/features.py _set_hyperv_defaults), if the host offers them.
ET.register_namespace("libosinfo", "http://libosinfo.org/xmlns/libvirt/domain/1.0")

HYPERV_DEFAULT = ["relaxed", "vapic", "spinlocks", "vpindex", "runtime", "synic",
                  "stimer", "frequencies", "tlbflush", "ipi", "avic"]


class SpecError(ValueError):
    """The wizard input is invalid (returned to the user as a 400)."""


# ---- host resources -------------------------------------------------------

def _domain_caps(conn, arch: str) -> Optional[ET.Element]:
    try:
        return ET.fromstring(conn.getDomainCapabilities(None, arch, "q35", "kvm", 0))
    except Exception:
        return None


def _uefi_available(caps: Optional[ET.Element]) -> bool:
    if caps is None:
        return False
    if any(v.text == "efi" for v in caps.findall("os/enum[@name='firmware']/value")):
        return True
    return any("OVMF" in (v.text or "") or "edk2" in (v.text or "")
               for v in caps.findall("os/loader/value"))


def _cpu_options(caps: Optional[ET.Element]) -> Dict[str, Any]:
    """CPU modes and the named models this host can run (virsh domcapabilities)."""
    if caps is None:
        return {"modes": ["host-passthrough"], "models": [], "host_model": ""}
    modes = [m.get("name") for m in caps.findall("cpu/mode") if m.get("supported") == "yes"
             and m.get("name") in ("host-passthrough", "host-model", "custom")]
    models = sorted({(m.text or "").strip() for m in caps.findall("cpu/mode[@name='custom']/model")
                     if m.get("usable") == "yes" and (m.text or "").strip()}, key=str.lower)
    host_model = (caps.findtext("cpu/mode[@name='host-model']/model") or "").strip()
    return {"modes": modes or ["host-passthrough"], "models": models, "host_model": host_model}


def host_resources(host: str) -> Dict[str, Any]:
    conn, lock = lv._get_conn(host)
    with lock:
        info = conn.getInfo()  # [arch, memory MiB, cpus, mhz, nodes, sockets, cores, threads]
        arch = info[0]
        pools = []
        try:
            for p in conn.listAllStoragePools(0):
                try:
                    root = ET.fromstring(p.XMLDesc(0))
                    active = bool(p.isActive())
                    _state, cap, alloc, avail = p.info() if active else (0, 0, 0, 0)
                    pools.append({
                        "name": p.name(),
                        "type": root.get("type", ""),
                        "active": active,
                        "path": (root.findtext("target/path") or "").strip(),
                        "capacity_bytes": int(cap),
                        "available_bytes": int(avail),
                    })
                except Exception:
                    continue
        except Exception:
            pass
        networks = []
        try:
            for n in conn.listAllNetworks(0):
                try:
                    networks.append({
                        "name": n.name(),
                        "active": bool(n.isActive()),
                        "bridge": _call_safe(n.bridgeName),
                    })
                except Exception:
                    continue
        except Exception:
            pass
        caps = _domain_caps(conn, arch)
        uefi = _uefi_available(caps)
        cpu_opts = _cpu_options(caps)
        hyperv = [v.text for v in caps.findall("features/hyperv/enum[@name='features']/value")] if caps is not None else []
    transport = lv._host_cfg(host).transport
    return {
        "host": host,
        "arch": arch,
        "host_memory_mib": int(info[1]),
        "host_cpus": int(info[2]),
        "uefi_available": uefi,
        "cpu": cpu_opts,
        "hyperv_features": hyperv,
        "pools": sorted(pools, key=lambda p: p["name"]),
        "networks": sorted(networks, key=lambda n: n["name"]),
        "transport": transport,
    }


def _call_safe(fn) -> str:
    try:
        return fn() or ""
    except Exception:
        return ""


def pool_volumes(host: str, pool: str) -> List[Dict[str, Any]]:
    conn, lock = lv._get_conn(host)
    with lock:
        try:
            p = conn.storagePoolLookupByName(pool)
        except Exception as e:
            raise SpecError(f"unknown storage pool: {pool}") from e
        if not p.isActive():
            raise SpecError(f"storage pool '{pool}' is not active")
        try:
            p.refresh(0)
        except Exception:
            pass
        out = []
        for v in p.listAllVolumes(0):
            try:
                _t, cap, alloc = v.info()
                out.append({"name": v.name(), "path": v.path(), "capacity_bytes": int(cap)})
            except Exception:
                continue
    return sorted(out, key=lambda v: v["name"])


# ---- spec validation -------------------------------------------------------

def _get(d: Dict[str, Any], key: str, default=None):
    v = d.get(key, default)
    return v.strip() if isinstance(v, str) else v


def validate_spec(spec: Dict[str, Any], res: Dict[str, Any]) -> Dict[str, Any]:
    """Normalize and check the wizard input. Raises SpecError with a clear message."""
    errors: List[str] = []
    s: Dict[str, Any] = {}
    active_pools = {p["name"] for p in res["pools"] if p["active"]}

    def _pool_ok(name: str) -> bool:
        return name in active_pools

    s["name"] = _get(spec, "name", "")
    if not NAME_RE.match(s["name"] or ""):
        errors.append("Name must be 1-63 characters: letters, digits, '.', '_' or '-' (not starting with a symbol).")

    try:
        s["vcpus"] = int(spec.get("vcpus", 0))
        if not 1 <= s["vcpus"] <= max(1, res["host_cpus"]):
            errors.append(f"vCPUs must be between 1 and {res['host_cpus']} (host CPUs).")
    except (TypeError, ValueError):
        errors.append("vCPUs must be a number.")
    try:
        s["memory_mib"] = int(spec.get("memory_mib", 0))
        if not 128 <= s["memory_mib"] <= res["host_memory_mib"]:
            errors.append(f"Memory must be between 128 MiB and {res['host_memory_mib']} MiB (host memory).")
    except (TypeError, ValueError):
        errors.append("Memory must be a number.")

    s["os"] = _get(spec, "os", "")
    s["osinfo"] = osinfo.lookup(s["os"]) if s["os"] else None
    if not s["osinfo"]:
        errors.append("Choose the operating system.")

    s["firmware"] = _get(spec, "firmware", "bios")
    if s["firmware"] not in ("bios", "uefi"):
        errors.append("Firmware must be bios or uefi.")
    elif s["firmware"] == "uefi" and not res["uefi_available"]:
        errors.append("UEFI firmware (OVMF) is not installed on this host.")

    inst = spec.get("install") or {}
    s["install"] = _get(inst, "type", "none")
    if s["install"] not in ("iso", "import", "pxe", "none"):
        errors.append("Install method must be iso, import, pxe or none.")
    s["iso"] = None
    if s["install"] == "iso":
        iso_pool, iso_vol = _get(inst, "iso_pool", ""), _get(inst, "iso_volume", "")
        if iso_pool and iso_vol and _pool_ok(iso_pool):
            s["iso"] = {"pool": iso_pool, "volume": iso_vol}
        else:
            errors.append("Choose the installation ISO from a storage pool.")

    disk = spec.get("disk") or {}
    s["disk_mode"] = _get(disk, "mode", "none")
    hw = s["osinfo"]["hw"] if s["osinfo"] else osinfo.hardware(None)
    s["disk_bus"] = _get(disk, "bus", hw["disk_bus"])
    if s["disk_bus"] not in hw["disk_buses"]:
        machine = "Q35" if hw["machine"] == "q35" else "i440FX"
        errors.append(f"Disk bus on machine type {machine} must be one of: {', '.join(hw['disk_buses'])}.")
    if s["disk_mode"] == "new":
        pool = next((p for p in res["pools"] if p["name"] == _get(disk, "pool", "")), None)
        if pool is None:
            errors.append("Choose a storage pool for the new disk.")
        elif not pool["active"]:
            errors.append(f"Storage pool '{pool['name']}' is not active.")
        try:
            size = int(disk.get("size_gib", 0))
            if not 1 <= size <= 65536:
                errors.append("Disk size must be between 1 and 65536 GiB.")
        except (TypeError, ValueError):
            size = 0
            errors.append("Disk size must be a number.")
        fmt = _get(disk, "format", "qcow2")
        if pool is not None and pool["type"] not in FILE_POOL_TYPES:
            fmt = "raw"  # block/rbd/logical pools hold raw volumes
        if fmt not in ("qcow2", "raw"):
            errors.append("Disk format must be qcow2 or raw.")
        s["new_disk"] = {"pool": pool["name"] if pool else "", "pool_type": pool["type"] if pool else "",
                         "size_gib": size, "format": fmt}
    elif s["disk_mode"] == "existing":
        pool, vol = _get(disk, "pool", ""), _get(disk, "volume", "")
        fmt = _get(disk, "format", "") or ("qcow2" if vol.endswith(".qcow2") else "raw")
        if fmt not in ("qcow2", "raw"):
            errors.append("Disk format must be qcow2 or raw.")
        if pool and vol and _pool_ok(pool):
            s["existing_disk"] = {"pool": pool, "volume": vol, "format": fmt}
        else:
            errors.append("Choose the existing disk from a storage pool.")
    elif s["disk_mode"] != "none":
        errors.append("Disk must be new, existing or none.")

    net = spec.get("network") or {}
    s["net_type"] = _get(net, "type", "none")
    s["net_source"] = _get(net, "source", "")
    s["net_model"] = _get(net, "model", hw["nic"])
    if s["net_type"] not in ("network", "none"):
        errors.append("Network must be one of this host's libvirt networks, or none.")
    elif s["net_type"] == "network" and s["net_source"] not in {n["name"] for n in res["networks"]}:
        errors.append("Choose one of this host's libvirt networks.")
    if s["net_model"] not in ("virtio", "e1000e", "e1000", "rtl8139"):
        errors.append("NIC model must be virtio, e1000e, e1000 or rtl8139.")

    if s["install"] == "import" and s["disk_mode"] != "existing":
        errors.append("'Import existing disk' needs an existing disk (Storage step).")
    if s["install"] == "pxe" and s["net_type"] == "none":
        errors.append("Network boot (PXE) needs a network.")

    # ---- CPU model + topology ----
    cpu = spec.get("cpu") or {}
    s["cpu_mode"] = _get(cpu, "mode", "host-passthrough")
    s["cpu_model"] = _get(cpu, "model", "")
    if s["cpu_mode"] not in res["cpu"]["modes"]:
        errors.append(f"CPU mode '{s['cpu_mode']}' is not supported on this host.")
    elif s["cpu_mode"] == "custom" and s["cpu_model"] not in res["cpu"]["models"]:
        errors.append("Choose one of the CPU models this host supports.")
    s["topology"] = None
    topo = cpu.get("topology")
    if topo:
        try:
            t = {k: int(topo.get(k, 0)) for k in ("sockets", "cores", "threads")}
            if min(t.values()) < 1:
                errors.append("Sockets, cores and threads must each be at least 1.")
            elif "vcpus" in s and t["sockets"] * t["cores"] * t["threads"] != s["vcpus"]:
                errors.append(
                    f"Topology {t['sockets']}×{t['cores']}×{t['threads']} = "
                    f"{t['sockets'] * t['cores'] * t['threads']} does not match {s['vcpus']} vCPUs."
                )
            s["topology"] = t
        except (TypeError, ValueError, AttributeError):
            errors.append("Sockets, cores and threads must be numbers.")

    s["start"] = bool(spec.get("start", True))
    if errors:
        raise SpecError("\n".join(errors))
    return s


def _new_volume_name(s: Dict[str, Any]) -> str:
    nd = s["new_disk"]
    if nd["pool_type"] in FILE_POOL_TYPES:
        return f"{s['name']}.{'qcow2' if nd['format'] == 'qcow2' else 'img'}"
    return s["name"]


# ---- XML ------------------------------------------------------------------

def _sub(parent: ET.Element, tag: str, text: Optional[str] = None, **attrs: str) -> ET.Element:
    el = ET.SubElement(parent, tag, {k.rstrip("_"): v for k, v in attrs.items()})
    if text is not None:
        el.text = text
    return el


def build_domain_xml(s: Dict[str, Any], res: Dict[str, Any]) -> str:
    dom = ET.Element("domain", {"type": "kvm"})
    _sub(dom, "name", s["name"])
    if s["osinfo"]["uri"]:  # same metadata virt-manager writes
        md = _sub(dom, "metadata")
        lo = ET.SubElement(md, "{http://libosinfo.org/xmlns/libvirt/domain/1.0}libosinfo")
        ET.SubElement(lo, "{http://libosinfo.org/xmlns/libvirt/domain/1.0}os", id=s["osinfo"]["uri"])
    _sub(dom, "memory", str(s["memory_mib"]), unit="MiB")
    _sub(dom, "currentMemory", str(s["memory_mib"]), unit="MiB")
    _sub(dom, "vcpu", str(s["vcpus"]), placement="static")

    os_el = _sub(dom, "os")
    if s["firmware"] == "uefi":
        os_el.set("firmware", "efi")
        fw = _sub(os_el, "firmware")
        _sub(fw, "feature", enabled="no", name="secure-boot")
    hw = s["osinfo"]["hw"]
    q35 = hw["machine"] == "q35"
    _sub(os_el, "type", "hvm", arch=res["arch"], machine=hw["machine"])

    feats = _sub(dom, "features")
    _sub(feats, "acpi")
    _sub(feats, "apic")
    if hw["windows"]:
        offered = res.get("hyperv_features") or ["relaxed", "vapic", "spinlocks"]
        hv = _sub(feats, "hyperv", mode="custom")
        for f in HYPERV_DEFAULT:
            if f not in offered:
                continue
            if f in ("synic", "tlbflush", "ipi") and "vpindex" not in offered:
                continue
            if f == "stimer":
                if "synic" not in offered or "vpindex" not in offered:
                    continue
                st = _sub(hv, "stimer", state="on")
                _sub(st, "direct", state="on")
            elif f == "spinlocks":
                _sub(hv, "spinlocks", state="on", retries="8191")
            else:
                _sub(hv, f, state="on")
    if s["cpu_mode"] == "host-passthrough":
        cpu = _sub(dom, "cpu", mode="host-passthrough", check="none", migratable="on")
    elif s["cpu_mode"] == "host-model":
        cpu = _sub(dom, "cpu", mode="host-model", check="partial")
    else:
        cpu = _sub(dom, "cpu", mode="custom", match="exact", check="partial")
        _sub(cpu, "model", s["cpu_model"], fallback="allow")
    if s["topology"]:
        t = s["topology"]
        _sub(cpu, "topology", sockets=str(t["sockets"]), dies="1",
             cores=str(t["cores"]), threads=str(t["threads"]))
    clock = _sub(dom, "clock", offset=hw["clock"])  # Windows/Solaris: localtime
    _sub(clock, "timer", name="rtc", tickpolicy="catchup")
    _sub(clock, "timer", name="pit", tickpolicy="delay")
    _sub(clock, "timer", name="hpet", present="no")
    if hw["windows"]:
        _sub(clock, "timer", name="hypervclock", present="yes")
    _sub(dom, "on_poweroff", "destroy")
    _sub(dom, "on_reboot", "restart")
    _sub(dom, "on_crash", "destroy")
    pm = _sub(dom, "pm")
    _sub(pm, "suspend-to-mem", enabled="no")
    _sub(pm, "suspend-to-disk", enabled="no")

    devs = _sub(dom, "devices")

    # boot order: what you install from boots first, then the disk
    order = {"iso": ["cdrom", "disk"], "pxe": ["net", "disk"]}.get(s["install"], ["disk"])
    boot = {k: str(i + 1) for i, k in enumerate(order)}

    letters = {"virtio": iter("abcdefghijklmnop"), "sata": iter("abcdefghijklmnop"),
               "ide": iter("abcd")}
    prefix = {"virtio": "vd", "sata": "sd", "scsi": "sd", "ide": "hd"}

    def target(bus: str) -> str:
        # sata and scsi share the "sd" names, so they share one counter
        it = letters["sata"] if bus in ("sata", "scsi") else letters[bus]
        return prefix[bus] + next(it)

    if s["disk_mode"] in ("new", "existing"):
        bus = s["disk_bus"]
        if s["disk_mode"] == "new":
            nd = s["new_disk"]
            d = _sub(devs, "disk", type="volume", device="disk")
            _sub(d, "driver", name="qemu", type=nd["format"], discard="unmap")
            _sub(d, "source", pool=nd["pool"], volume=_new_volume_name(s))
        else:
            ed = s["existing_disk"]
            d = _sub(devs, "disk", type="volume", device="disk")
            _sub(d, "driver", name="qemu", type=ed["format"], discard="unmap")
            _sub(d, "source", pool=ed["pool"], volume=ed["volume"])
        _sub(d, "target", dev=target(bus), bus=bus)
        _sub(d, "boot", order=boot["disk"])

    if s["install"] == "iso":
        iso = s["iso"]
        c = _sub(devs, "disk", type="volume", device="cdrom")
        _sub(c, "driver", name="qemu", type="raw")
        _sub(c, "source", pool=iso["pool"], volume=iso["volume"])
        cd_bus = "sata" if q35 else "ide"  # Q35 has no IDE
        _sub(c, "target", dev=target(cd_bus), bus=cd_bus)
        _sub(c, "readonly")
        _sub(c, "boot", order=boot["cdrom"])

    if s["disk_mode"] != "none" and s["disk_bus"] == "scsi":
        _sub(devs, "controller", type="scsi", model="virtio-scsi")

    if s["net_type"] != "none":
        i = _sub(devs, "interface", type="network")
        _sub(i, "source", network=s["net_source"])
        _sub(i, "model", type=s["net_model"])
        if "net" in boot:
            _sub(i, "boot", order=boot["net"])

    if hw["usb3"]:
        _sub(devs, "controller", type="usb", model="qemu-xhci")
    else:  # libvirt picks the machine's default USB controller
        _sub(devs, "controller", type="usb", index="0")
    _sub(devs, "input", type="tablet", bus="usb")
    ser = _sub(devs, "serial", type="pty")
    _sub(ser, "target", port="0")
    con = _sub(devs, "console", type="pty")
    _sub(con, "target", type="serial", port="0")
    ch = _sub(devs, "channel", type="unix")
    _sub(ch, "target", type="virtio", name="org.qemu.guest_agent.0")
    # VNC must be reachable from Webvirt: loopback is fine for ssh tunnels and
    # the local socket; qemu+tcp hosts are reached directly, so listen on all.
    listen = "0.0.0.0" if res["transport"] == "tcp" else "127.0.0.1"
    _sub(devs, "graphics", type="vnc", port="-1", autoport="yes", listen=listen)
    v = _sub(devs, "video")
    _sub(v, "model", type="vga", vram="16384", heads="1", primary="yes")
    # virtio balloon / rng only when the OS has drivers for them
    if hw["virtio_balloon"]:
        _sub(devs, "memballoon", model="virtio")
    if hw["virtio_rng"]:
        rng = _sub(devs, "rng", model="virtio")
        _sub(rng, "backend", "/dev/urandom", model="random")

    ET.indent(dom, space="  ")
    return ET.tostring(dom, encoding="unicode") + "\n"


# ---- create -----------------------------------------------------------------

def preview(host: str, spec: Dict[str, Any]) -> Dict[str, Any]:
    res = host_resources(host)
    s = validate_spec(spec, res)
    return {"xml": build_domain_xml(s, res), "volume": _new_volume_name(s) if s["disk_mode"] == "new" else None}


def create_vm(host: str, spec: Dict[str, Any]) -> Dict[str, Any]:
    res = host_resources(host)
    s = validate_spec(spec, res)
    xml = build_domain_xml(s, res)

    conn, lock = lv._get_conn(host)
    created_vol = None
    with lock:
        try:
            conn.lookupByName(s["name"])
            raise SpecError(f"A VM named '{s['name']}' already exists on {host}.")
        except SpecError:
            raise
        except Exception:
            pass  # not found: good

        if s["disk_mode"] == "new":
            nd = s["new_disk"]
            pool = conn.storagePoolLookupByName(nd["pool"])
            vname = _new_volume_name(s)
            try:
                pool.storageVolLookupByName(vname)
                raise SpecError(f"Volume '{vname}' already exists in pool '{nd['pool']}'.")
            except SpecError:
                raise
            except Exception:
                pass
            vol = ET.Element("volume")
            _sub(vol, "name", vname)
            _sub(vol, "capacity", str(nd["size_gib"]), unit="GiB")
            if nd["pool_type"] in FILE_POOL_TYPES:
                _sub(vol, "allocation", "0", unit="GiB")
                tgt = _sub(vol, "target")
                _sub(tgt, "format", type=nd["format"])
            try:
                created_vol = pool.createXML(ET.tostring(vol, encoding="unicode"), 0)
            except Exception as e:
                raise RuntimeError(f"Could not create the disk volume: {e}") from e

        try:
            dom = conn.defineXML(xml)
        except Exception as e:
            if created_vol is not None:
                try:
                    created_vol.delete(0)
                except Exception:
                    pass
            raise RuntimeError(f"libvirt rejected the VM definition: {e}") from e

        started, warning = False, ""
        if s["start"]:
            try:
                dom.create()
                started = True
            except Exception as e:
                warning = f"The VM was created but could not be started: {e}"

    print(f"[create] host={host} vm={s['name']} started={started}", flush=True)
    return {"ok": True, "name": s["name"], "started": started, "warning": warning, "xml": xml}
