"""
WebSocket-to-VNC proxy (websockify-equivalent).

Flow:
  1. POST /api/hosts/{host}/vms/{vm}/vnc  (authed)
       - libvirt gives the VM's VNC port + listen addr
       - we open an `ssh -N -L localport:<listen>:<vncport> user@host` tunnel
       - register a token -> {local_port, ssh_proc} and return it
  2. WS /vnc/ws/{token}  (noVNC client connects here, same origin)
       - verify the session cookie (must be authed)
       - accept the WebSocket, open a TCP socket to the local tunnel port
       - pump bytes both ways until either side closes

Everything runs over the single public port (no separate websockify process).
"""
from __future__ import annotations

import asyncio
import os
import secrets
import socket
import subprocess
import threading
import time
from typing import Dict, Optional
from pathlib import Path
from urllib.parse import urlparse

from . import host_store

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from .auth import COOKIE_NAME, _verify
from .libvirt_api import vm_vnc_info, HostUnreachable, VmNotFound

router = APIRouter()

VNC_SESSION_TTL = 600  # seconds an idle tunnel stays alive

_lock = threading.Lock()
_sessions: Dict[str, dict] = {}  # token -> {host, vm, local_port, ssh_proc, created_at, last_seen, owner_sid}


def _alloc_local_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _ssh_target(uri: str) -> str:
    """user@host from a qemu+ssh://user@host/system URI."""
    p = urlparse(uri)
    user = p.username or "root"
    host = p.hostname or "localhost"
    return f"{user}@{host}"


def _spawn_tunnel(
    ssh_target: str,
    vnc_port: int,
    listen: str,
    key_file: str = "",
    port: Optional[int] = None,
    extra: Optional[list] = None,
) -> tuple[Optional[subprocess.Popen], int]:
    local_port = _alloc_local_port()
    target_host = listen if listen and listen not in ("0.0.0.0", "::", "*") else "127.0.0.1"
    args = [
        "ssh", "-N",
        "-L", f"127.0.0.1:{local_port}:{target_host}:{vnc_port}",
        # The host key must already be in known_hosts (same rule as libvirt's
        # own qemu+ssh connection); an unknown or changed key is refused.
        "-o", "StrictHostKeyChecking=yes",
        "-o", "BatchMode=yes",
        "-o", "ExitOnForwardFailure=yes",
        "-o", "ServerAliveInterval=30",
        "-o", "ServerAliveCountMax=3",
    ]
    # Per-host key (expands ~ and uses an absolute path to the mounted key).
    if key_file:
        kf = os.path.expanduser(key_file)
        args += ["-i", kf]
    if port:
        args += ["-p", str(port)]
    args += extra or []
    args.append(ssh_target)
    print(
        f"[vnc] spawning ssh tunnel: {ssh_target}  127.0.0.1:{local_port} -> "
        f"{target_host}:{vnc_port} (key={key_file or 'default'})",
        flush=True,
    )
    try:
        proc = subprocess.Popen(
            args,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
    except FileNotFoundError as e:
        raise RuntimeError("openssh client (ssh) not found in PATH") from e

    # Wait until the local forward actually accepts a TCP connection (or ssh exits).
    deadline = time.time() + 8.0
    last_err = ""
    while time.time() < deadline:
        rc = proc.poll()
        if rc is not None:
            err = b""
            try:
                err = proc.stderr.read() or b""
            except Exception:
                pass
            raise RuntimeError(
                f"ssh tunnel exited (rc={rc}): {err.decode(errors='replace').strip()}"
            )
        try:
            s = socket.create_connection(("127.0.0.1", local_port), timeout=1)
            s.close()
            return proc, local_port
        except Exception as e:
            last_err = str(e)
            time.sleep(0.15)
    raise RuntimeError(
        f"ssh tunnel did not become ready on 127.0.0.1:{local_port} within 8s: {last_err}"
    )


def _probe_vnc_host(target_host: str, target_port: int, timeout: float = 5.0) -> None:
    """Verify the target actually speaks RFB (a real VNC server is there).

    Works for both the local SSH-tunnel port (127.0.0.1:<local>) in ssh mode and
    a direct <host>:<port> in direct mode. Uses a throwaway connection — VNC
    servers accept multiple concurrent clients, so the noVNC session later opens
    its own fresh connection and the server sends the RFB greeting again."""
    deadline = time.time() + timeout
    last = ""
    while time.time() < deadline:
        try:
            s = socket.create_connection((target_host, target_port), timeout=2)
            try:
                s.settimeout(2)
                greeting = s.recv(13)
            finally:
                s.close()
            if greeting.startswith(b"RFB "):
                print(f"[vnc] probe ok at {target_host}:{target_port}: {greeting!r}", flush=True)
                return
            last = f"unexpected greeting {greeting!r}"
        except Exception as e:
            last = str(e)
            time.sleep(0.2)
    raise RuntimeError(
        f"VNC server did not answer RFB handshake at {target_host}:{target_port}: {last}"
    )


def _direct_target_host(uri: str, listen: str) -> str:
    """Resolve the host to connect to in direct mode (no SSH tunnel).

    Uses the VNC `listen` address from the live XML — unless it's wildcard
    (0.0.0.0/::/*, meaning the VNC is bound on all the host's interfaces), in
    which case we fall back to the hypervisor hostname from the qemu+ssh URI.
    A localhost bind (127.0.0.1) is rejected: the container can't reach the
    host's loopback, so direct mode won't work — the user must use ssh mode or
    reconfigure the VM's VNC to listen on a reachable address.
    """
    if listen in ("127.0.0.1", "::1", "localhost"):
        raise RuntimeError(
            "VNC is bound to localhost (127.0.0.1); direct mode can't reach it "
            "from the container. Use vnc.mode = ssh, or reconfigure the VM's "
            "<graphics listen=...> to 0.0.0.0 or a host LAN IP."
        )
    if listen in ("0.0.0.0", "::", "*", ""):
        return urlparse(uri).hostname or "localhost"
    return listen


def create_vnc_session(host: str, vm: str, owner_sid: str) -> dict:
    from .config import get_config

    cfg = get_config()
    if host not in cfg.hosts:
        raise RuntimeError(f"unknown host: {host}")
    hcfg = cfg.hosts[host]
    uri = hcfg.connection_uri
    transport = hcfg.transport  # 'ssh', 'tcp', ...
    key_file = hcfg.key_file if hcfg.auth_type == "ssh_key" else ""

    info = vm_vnc_info(host, vm)
    if not info.get("port"):
        raise RuntimeError(
            "VM has no VNC graphics device configured, or it is not running yet "
            "(autoport port is unassigned until the domain is running)."
        )
    if info.get("state") not in ("running",):
        raise RuntimeError(f"VM is {info.get('state')}, cannot open VNC")
    vnc_port = int(info["port"])
    listen = info.get("listen", "127.0.0.1")
    mode = (cfg.vnc.mode or "ssh").lower()
    if mode not in ("ssh", "direct"):
        mode = "ssh"

    # Decide how the WS-to-VNC proxy reaches the VNC port:
    #   - tcp transport host: always direct (no ssh credentials to tunnel with)
    #   - unix (local socket): always direct, to the VNC port on this machine
    #   - ssh transport host: ssh tunnel unless vnc.mode = direct
    use_tunnel = transport == "ssh" and mode != "direct"

    ssh_proc = None
    if not use_tunnel:
        # Direct: connect straight to the VNC port. Only viable when the
        # container can route to the host and the VNC is bound to a reachable
        # address (not 127.0.0.1).
        if transport == "unix":
            # Local libvirt socket: the VMs run on this same machine (the
            # container uses the host network), so the host's loopback works.
            target_host = listen if listen and listen not in ("0.0.0.0", "::", "*") else "127.0.0.1"
        else:
            target_host = _direct_target_host(uri, listen)
        target_port = vnc_port
        try:
            _probe_vnc_host(target_host, target_port)
        except Exception as e:
            raise RuntimeError(
                f"VNC unreachable directly at {target_host}:{target_port} "
                f"({transport} host, listen={listen}): {e}. Ensure the VM's VNC is "
                f"bound to a reachable address (not 127.0.0.1) and the container "
                f"can route to the host; for ssh-transport hosts you can also set "
                f"[vnc] mode = ssh to tunnel."
            )
    else:
        # ssh tunnel to the host (uses the per-host key_file if set, else the
        # default mapped key / ssh-agent).
        ssh_target = _ssh_target(uri)
        extra = None
        if hcfg.managed:
            extra = host_store.ssh_options(Path(hcfg.ssh_dir) / "known_hosts")
        proc, local_port = _spawn_tunnel(
            ssh_target, vnc_port, listen, key_file, port=urlparse(uri).port, extra=extra
        )
        try:
            _probe_vnc_host("127.0.0.1", local_port)
        except Exception as e:
            try:
                proc.terminate()
            except Exception:
                pass
            raise RuntimeError(
                f"VNC unreachable on {host} (vnc_port={vnc_port}, "
                f"listen={listen}): {e}"
            )
        ssh_proc = proc
        target_host = "127.0.0.1"
        target_port = local_port

    # Report the method actually used for this connection (not the [vnc] setting).
    actual_mode = "ssh" if use_tunnel else "direct"
    token = secrets.token_urlsafe(32)
    with _lock:
        _sessions[token] = {
            "host": host,
            "vm": vm,
            "target_host": target_host,
            "target_port": target_port,
            "ssh_proc": ssh_proc,  # None in direct mode
            "mode": actual_mode,
            "created_at": time.time(),
            "last_seen": time.time(),
            "owner_sid": owner_sid,
        }
    print(
        f"[vnc] session created: host={host} vm={vm} mode={actual_mode} "
        f"target={target_host}:{target_port} vnc_port={vnc_port} listen={listen}",
        flush=True,
    )
    return {
        "token": token,
        "path": f"/vnc/ws/{token}",
        "vnc_port": vnc_port,
        "mode": actual_mode,
    }


def _destroy_session(token: str) -> None:
    with _lock:
        entry = _sessions.pop(token, None)
    if not entry:
        return
    proc = entry.get("ssh_proc")
    if proc and proc.poll() is None:
        try:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except Exception:
                proc.kill()
        except Exception:
            pass


def drop_host_sessions(host: str) -> None:
    with _lock:
        tokens = [t for t, e in _sessions.items() if e["host"] == host]
    for t in tokens:
        _destroy_session(t)


def _gc_sessions() -> None:
    now = time.time()
    stale = []
    with _lock:
        for token, entry in list(_sessions.items()):
            if now - entry["last_seen"] > VNC_SESSION_TTL:
                stale.append(token)
    for t in stale:
        _destroy_session(t)


def start_reaper() -> None:
    async def _loop():
        while True:
            await asyncio.sleep(30)
            _gc_sessions()

    try:
        asyncio.get_running_loop().create_task(_loop())
    except RuntimeError:
        # No running loop yet (startup not finished) — caller will start it.
        pass


def _ws_session(websocket: WebSocket):
    """Resolve the session from the WS handshake cookie; returns Session or None."""
    cookie = websocket.headers.get("cookie", "")
    val = None
    for part in cookie.split(";"):
        k, _, v = part.strip().partition("=")
        if k == COOKIE_NAME and v:
            val = v
            break
    sid = _verify(val) if val else None
    if not sid:
        return None
    from . import auth as _auth
    from .config import get_config
    s = _auth.store.get(sid)
    if s is not None and s.kind != get_config().auth.mode:
        return None
    return s


# ---- routes ---------------------------------------------------------------

async def _pump(ws: WebSocket, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    async def tcp_to_ws():
        try:
            while True:
                data = await reader.read(65536)
                if not data:
                    break
                await ws.send_bytes(data)
        except Exception:
            pass
        finally:
            try:
                await ws.close(code=1000)
            except Exception:
                pass

    async def ws_to_tcp():
        try:
            while True:
                data = await ws.receive_bytes()
                writer.write(data)
                await writer.drain()
        except WebSocketDisconnect:
            pass
        except Exception:
            pass
        finally:
            try:
                writer.close()
            except Exception:
                pass

    await asyncio.gather(tcp_to_ws(), ws_to_tcp(), return_exceptions=True)
    try:
        await writer.wait_closed()
    except Exception:
        pass


@router.websocket("/vnc/ws/{token}")
async def vnc_ws(websocket: WebSocket, token: str):
    # 1. session cookie must be present (authed user)
    session = _ws_session(websocket)
    from .config import get_config
    auth_on = get_config().auth.mode != "none"
    if auth_on and session is None:
        await websocket.close(code=4401)  # custom: unauthenticated
        return
    # 2. token must map to a live VNC session
    with _lock:
        entry = _sessions.get(token)
        if entry:
            if auth_on and (session is None or entry["owner_sid"] != session.sid):
                # token bound to another user
                entry = None
        # In direct mode there's no ssh_proc; only check it in ssh mode.
        ssh_proc = entry.get("ssh_proc") if entry else None
        if not entry or (ssh_proc is not None and ssh_proc.poll() is not None):
            await websocket.accept()
            await websocket.close(code=4404)
            return
        entry["last_seen"] = time.time()
        target_host = entry["target_host"]
        target_port = entry["target_port"]
        mode = entry.get("mode", "ssh")

    # 3. accept WS and open TCP to the target (local SSH tunnel port in ssh
    #    mode, or the host's VNC port directly in direct mode)
    print(f"[vnc] ws connect ({mode}) -> {target_host}:{target_port}", flush=True)
    await websocket.accept()
    try:
        reader, writer = await asyncio.open_connection(target_host, target_port)
    except Exception as e:
        print(f"[vnc] tcp connect to {target_host}:{target_port} failed: {e}", flush=True)
        await websocket.close(code=1011)
        return

    try:
        await _pump(websocket, reader, writer)
    finally:
        print(f"[vnc] ws session ended ({target_host}:{target_port})", flush=True)
        # keep the session alive for quick reconnects; reaper will clean up.
        pass
