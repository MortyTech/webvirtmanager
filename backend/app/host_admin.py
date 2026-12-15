"""API for adding, testing and removing hosts from the web UI."""
from __future__ import annotations

import asyncio
import shutil
import tempfile
from pathlib import Path
from typing import Any, Dict, List

from fastapi import APIRouter, Body, Depends, HTTPException, Request

from . import host_store as hs
from . import libvirt_api as lv
from .config import Config, get_config, managed_host, reload_config
from .vnc_proxy import drop_host_sessions

TEST_TIMEOUT = 20.0


def can_manage(cfg: Config, request: Request) -> bool:
    m = cfg.management
    if not m.enabled:
        return False
    if cfg.auth.mode != "oidc" or not m.admin_groups:
        return True
    session = getattr(request.state, "session", None)
    return bool(session and set(session.groups) & set(m.admin_groups))


def _require(request: Request) -> Config:
    cfg = get_config()
    if not can_manage(cfg, request):
        raise HTTPException(403, detail="Host management is not allowed.")
    return cfg


router = APIRouter(prefix="/api/admin")


def _bad(e: Exception) -> HTTPException:
    return HTTPException(400, detail=str(e))


def _existing(cfg: Config, name: str) -> Dict[str, Any]:
    rec = hs.load(cfg.management.data_dir).get(name)
    if rec is None:
        raise HTTPException(404, detail="Only hosts added in the web UI can be changed.")
    return rec


@router.get("/public-key")
def public_key(cfg: Config = Depends(_require)):
    try:
        return {"public_key": hs.public_key(cfg.management.data_dir)}
    except (hs.HostError, OSError) as e:
        raise _bad(e)


@router.get("/hosts/{name}")
def get_host(name: str, cfg: Config = Depends(_require)):
    """The edit form. Secrets are never returned, only whether they are set."""
    rec = _existing(cfg, name)
    out = {k: v for k, v in rec.items() if k not in ("password", "key")}
    out["password_set"] = bool(rec.get("password"))
    out["own_key"] = rec.get("key", "webvirt") != "webvirt"
    return out


@router.post("/scan")
def scan(payload: dict = Body(...), cfg: Config = Depends(_require)):
    """The host's SSH key fingerprints, for the user to confirm."""
    try:
        rec = hs.parse_form({**payload, "kind": "ssh", "name": payload.get("name") or "scan"})
        keys = hs.scan_host_keys(rec["address"], rec["port"])
        known = hs.known_lines(Path(cfg.management.data_dir) / "known_hosts", rec["address"], rec["port"])
    except hs.HostError as e:
        raise _bad(e)
    if all(k["line"] in known for k in keys):
        status = "trusted"
    else:
        status = "changed" if known else "new"
    return {"status": status, "keys": [{"type": k["type"], "fingerprint": k["fingerprint"]} for k in keys]}


def _prepare(cfg: Config, payload: dict, work: str):
    """Build the record plus a temporary ssh directory (known_hosts + key)."""
    data = Path(cfg.management.data_dir)
    rec = hs.parse_form(payload)
    old = hs.load(str(data)).get(rec["name"])
    if rec["kind"] == "tcp-sasl" and not rec["password"]:
        rec["password"] = (old or {}).get("password", "")
        if not rec["password"]:
            raise hs.HostError("SASL needs a password.")
    lines: List[str] = []
    new_key = ""
    if rec["kind"] == "ssh":
        confirmed = set(payload.get("fingerprints") or [])
        lines = [k["line"] for k in hs.scan_host_keys(rec["address"], rec["port"])
                 if k["fingerprint"] in confirmed]
        if not lines:
            raise hs.HostError("Fetch the host key and confirm its fingerprint first.")
        (Path(work) / "keys").mkdir()
        new_key = str(payload.get("private_key") or "").strip()
        if new_key:
            rec["key"] = f"host-{rec['name']}"
            hs.store_private_key(Path(work) / "keys" / rec["key"], new_key)
        else:
            rec["key"] = "webvirt"
            if payload.get("keep_key") and old and old.get("key", "webvirt") != "webvirt":
                rec["key"] = old["key"]
            src = hs.default_key(str(data)) if rec["key"] == "webvirt" else data / "keys" / rec["key"]
            shutil.copy(src, Path(work) / "keys" / rec["key"])
        hs.set_known_lines(Path(work) / "known_hosts", rec["address"], rec["port"], lines)
    return rec, lines, bool(new_key)


def _connect(rec: Dict[str, Any], work: str) -> Dict[str, Any]:
    if not lv.HAS_LIBVIRT:
        raise hs.HostError("libvirt is not available.")
    conn = lv._open_conn(managed_host(rec, work))
    try:
        return {"hostname": conn.getHostname(), "libvirt_version": _version(conn.getLibVersion()),
                "vms": len(conn.listAllDomains())}
    finally:
        conn.close()


def _version(v: int) -> str:
    return f"{v // 1000000}.{v // 1000 % 1000}.{v % 1000}"


async def _try(cfg: Config, payload: dict, work: str):
    try:
        rec, lines, new_key = await asyncio.to_thread(_prepare, cfg, payload, work)
        info = await asyncio.wait_for(asyncio.to_thread(_connect, rec, work), TEST_TIMEOUT)
    except asyncio.TimeoutError:
        raise HTTPException(400, detail="Timed out connecting to libvirt.")
    except Exception as e:
        raise _bad(e)
    return rec, lines, new_key, info


@router.post("/test")
async def test_host(payload: dict = Body(...), cfg: Config = Depends(_require)):
    with tempfile.TemporaryDirectory(prefix="webvirt-test-") as work:
        *_, info = await _try(cfg, payload, work)
    return {"ok": True, **info}


@router.post("/hosts")
async def save_host(payload: dict = Body(...), cfg: Config = Depends(_require)):
    """Add a host, or edit one (replace=true). Saved only if it connects."""
    name = str(payload.get("name") or "").strip()
    data = Path(cfg.management.data_dir)
    if payload.get("replace"):
        _existing(cfg, name)
    elif name in cfg.hosts or name in hs.load(str(data)):
        raise HTTPException(409, detail=f"A host named '{name}' already exists.")
    with tempfile.TemporaryDirectory(prefix="webvirt-test-") as work:
        rec, lines, new_key, info = await _try(cfg, payload, work)
        try:
            with hs.lock:
                hosts = hs.load(str(data))
                if rec["kind"] == "ssh":
                    if new_key:
                        hs.store_private_key(data / "keys" / rec["key"],
                                             (Path(work) / "keys" / rec["key"]).read_text())
                    hs.set_known_lines(data / "known_hosts", rec["address"], rec["port"], lines)
                old = hosts.get(rec["name"])
                hosts[rec["name"]] = rec
                _cleanup(data, old, hosts)
                hs.save(str(data), hosts)
                reload_config()
        except (OSError, hs.HostError, RuntimeError) as e:
            raise _bad(e)
    lv.drop_host(rec["name"])
    drop_host_sessions(rec["name"])
    print(f"[hosts] saved '{rec['name']}' ({hs.uri_for(rec)})", flush=True)
    return {"ok": True, "name": rec["name"], **info}


def _cleanup(data: Path, old: Any, hosts: Dict[str, Any]) -> None:
    """Delete an uploaded key / host key no other UI host uses anymore."""
    if not old or old.get("kind") != "ssh":
        return
    key = old.get("key", "webvirt")
    if key != "webvirt" and not any(h.get("key") == key for h in hosts.values()):
        (data / "keys" / key).unlink(missing_ok=True)
    where = (old["address"], old["port"])
    if not any((h.get("address"), h.get("port")) == where and h.get("kind") == "ssh" for h in hosts.values()):
        hs.set_known_lines(data / "known_hosts", *where, [])


@router.delete("/hosts/{name}")
def delete_host(name: str, cfg: Config = Depends(_require)):
    """Remove the host from Webvirt only; nothing changes on the hypervisor."""
    data = Path(cfg.management.data_dir)
    try:
        with hs.lock:
            _existing(cfg, name)
            hosts = hs.load(str(data))
            old = hosts.pop(name)
            _cleanup(data, old, hosts)
            hs.save(str(data), hosts)
            reload_config()
    except (OSError, RuntimeError) as e:
        raise _bad(e)
    lv.drop_host(name)
    drop_host_sessions(name)
    print(f"[hosts] removed '{name}'", flush=True)
    return {"ok": True}
