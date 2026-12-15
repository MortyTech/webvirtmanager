"""
Configuration loader.

All configuration — OIDC, VNC mode, and the list of hosts — lives in a single INI
file read on startup and reloadable via SIGHUP or POST /api/config/reload.

Hosts are defined as their own INI sections (one per host) for granular control
over the connection transport and credentials:

    [node03]
    connection_uri = qemu+ssh://192.168.1.110/system
    auth_type = ssh_key            # mandatory; one of ssh_key | sasl | none
    key_file = ~/.ssh/id_rsa       # ssh_key only; omit to use the default key

    [node02]
    connection_uri = qemu+tcp://192.168.1.111/system
    auth_type = sasl               # qemu+tcp SASL -> username + password required
    username = admin
    password = MySecretPassword123

    [node04]
    connection_uri = qemu+tcp://192.168.1.112/system
    auth_type = none               # qemu+tcp plain (no auth); username/password ignored

Rules:
  - auth_type is MANDATORY for every host.
  - ssh_key: key_file is optional (defaults to the mapped ~/.ssh key).
  - sasl: username AND password are required (else the app refuses to start).
  - none: username/password are ignored even if present.

Authentication is chosen explicitly in the [auth] section:

    [auth]
    mode = oidc | local | none     # mandatory; the app refuses to start without it

Env overrides (take precedence over the file when set):
    CONFIG_PATH         path to the INI file            default: ./config.ini  (or /app/config.ini in container)
    AUTH_MODE           oidc | local | none (overrides [auth] mode)
    OIDC_ENABLED        legacy: "true" = oidc, "false" = none (use AUTH_MODE instead)
    SESSION_SECRET      signing key for the session cookie (auto-generated if unset)
    STATIC_DIR          directory of compiled frontend assets  default: ./static
"""
from __future__ import annotations

import configparser
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List
from urllib.parse import quote, urlparse

from . import host_store

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


class ConfigError(RuntimeError):
    """Raised on startup/reload when one or more host blocks are misconfigured
    (the app refuses to start; the message names every offending block)."""


def _as_bool(v: str, default: bool) -> bool:
    if v is None:
        return default
    s = v.strip().lower()
    if s in _TRUE:
        return True
    if s in _FALSE:
        return False
    return default


@dataclass
class OidcConfig:
    enabled: bool = True
    issuer: str = ""
    client_id: str = ""
    client_secret: str = ""
    client_type: str = "confidential"  # "confidential" | "public"
    redirect_url: str = ""
    backend_logout_url: str = ""
    scope: str = "openid profile email"
    groups_claim: str = "groups"
    allowed_groups: list = field(default_factory=list)  # [] = allow all (backward compatible)

    @property
    def is_public(self) -> bool:
        return self.client_type.strip().lower() == "public"


_AUTH_MODES = ("oidc", "local", "none")


@dataclass
class AuthConfig:
    mode: str = ""                # oidc | local | none  (mandatory)
    local_username: str = ""      # local only
    local_password_hash: str = "" # local only; scrypt hash from `python -m app.hashpw`
    source: str = ""              # where the mode came from (for the startup log)


@dataclass
class VncConfig:
    mode: str = "ssh"  # "ssh" (default) | "direct" — global override for ssh-transport hosts

    @property
    def is_direct(self) -> bool:
        return self.mode.strip().lower() == "direct"


@dataclass
class HostConfig:
    name: str
    connection_uri: str = ""
    auth_type: str = ""            # ssh_key | sasl | none  (mandatory)
    key_file: str = ""            # ssh_key only; "" = default mapped key
    username: str = ""            # sasl only
    password: str = ""            # sasl only
    managed: bool = False         # added in the web UI (editable there)
    ssh_dir: str = ""             # managed ssh hosts: holds known_hosts + ssh wrapper

    @property
    def libvirt_uri(self) -> str:
        """The URI libvirt actually opens."""
        if not (self.managed and self.ssh_dir):
            return self.connection_uri
        return (f"{self.connection_uri}?command={quote(str(host_store.wrapper(self.ssh_dir)))}"
                f"&keyfile={quote(self.key_file)}")

    @property
    def transport(self) -> str:
        """'ssh', 'tcp' or 'unix' from the libvirt URI scheme.

        qemu:///system (no host) and qemu+unix:///system are the local libvirt
        socket ('unix').
        """
        p = urlparse(self.connection_uri)
        scheme = (p.scheme or "").lower()
        if "+" in scheme:
            return scheme.split("+", 1)[1]
        if scheme == "qemu" and not p.hostname:
            return "unix"
        return scheme


@dataclass
class HostManagementConfig:
    enabled: bool = False         # allow adding/removing hosts in the web UI
    data_dir: str = "/app/data"   # hosts.json, SSH key and known_hosts
    admin_groups: list = field(default_factory=list)  # oidc: [] = every signed-in user


@dataclass
class Config:
    management: HostManagementConfig = field(default_factory=HostManagementConfig)
    auth: AuthConfig = field(default_factory=AuthConfig)
    oidc: OidcConfig = field(default_factory=OidcConfig)
    vnc: VncConfig = field(default_factory=VncConfig)
    hosts: Dict[str, HostConfig] = field(default_factory=dict)  # name -> HostConfig
    loaded_at: float = 0.0
    path: str = ""


class ConfigStore:
    """Thread-safe holder of the currently active config."""

    def __init__(self, path: str) -> None:
        self._path = path
        self._lock = threading.RLock()
        self._cfg: Config = Config(path=path)
        self.reload()  # raises ConfigError on misconfig -> app refuses to start

    def reload(self) -> Config:
        cfg = _parse_ini(self._path)
        _apply_auth_env(cfg)
        _validate_auth(cfg)
        with self._lock:
            self._cfg = cfg
        return cfg

    def get(self) -> Config:
        with self._lock:
            return self._cfg


def _strip_quotes(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"'):
        return s[1:-1]
    return s


# Sections that are NOT hosts.
_NON_HOST_SECTIONS = {"auth", "oidc", "vnc", "hosts", "host_management"}

_VALID_AUTH_TYPES = {"ssh_key", "sasl", "none"}


def _validate_hosts(hosts: Dict[str, HostConfig]) -> None:
    """Fail fast on misconfiguration, naming every offending block."""
    errors: List[str] = []
    for name, h in hosts.items():
        if not h.connection_uri:
            errors.append(f"[{name}]: missing 'connection_uri'")
        if not h.auth_type:
            errors.append(f"[{name}]: 'auth_type' is mandatory (one of: ssh_key, sasl, none)")
            continue  # no point checking further rules without an auth_type
        if h.auth_type not in _VALID_AUTH_TYPES:
            errors.append(
                f"[{name}]: invalid auth_type '{h.auth_type}' (must be ssh_key, sasl, or none)"
            )
            continue
        # transport <-> auth_type consistency
        t = h.transport
        if t == "ssh" and h.auth_type != "ssh_key":
            errors.append(f"[{name}]: qemu+ssh connection requires auth_type=ssh_key (got '{h.auth_type}')")
        elif t == "tcp" and h.auth_type not in ("sasl", "none"):
            errors.append(f"[{name}]: qemu+tcp connection requires auth_type=sasl or none (got '{h.auth_type}')")
        elif t == "unix" and h.auth_type != "none":
            errors.append(f"[{name}]: local socket (qemu:///system) requires auth_type=none (got '{h.auth_type}')")
        elif t not in ("ssh", "tcp", "unix"):
            errors.append(f"[{name}]: unsupported connection_uri transport '{t}' (use qemu+ssh, qemu+tcp or qemu:///system)")
        # per-auth_type credential rules
        if h.auth_type == "sasl":
            if not h.username:
                errors.append(f"[{name}]: auth_type=sasl requires 'username'")
            if not h.password:
                errors.append(f"[{name}]: auth_type=sasl requires 'password'")
        # ssh_key: key_file optional; none: username/password ignored
    if errors:
        raise ConfigError(
            "Host configuration error(s) — refusing to start:\n"
            + "\n".join("  - " + e for e in errors)
        )


def _parse_ini(path: str) -> Config:
    p = Path(path)
    cfg = Config(path=path, loaded_at=time.time())
    if not p.is_file():
        raise ConfigError(
            f"Config file not found: {path}. Copy config.ini.example to config.ini, "
            "set [auth] mode (oidc | local | none) and add your hosts."
        )

    parser = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=(";",))
    parser.optionxform = str  # preserve case for host keys / section names
    parser.read(path)

    auth = AuthConfig()
    if parser.has_section("auth"):
        auth.mode = parser.get("auth", "mode", fallback="").strip().lower()
        auth.source = "[auth] mode"
        auth.local_username = parser.get("auth", "username", fallback="").strip()
        auth.local_password_hash = _strip_quotes(parser.get("auth", "password_hash", fallback=""))
    elif parser.has_option("oidc", "enabled"):
        # Legacy config: [oidc] enabled = true/false, no [auth] section.
        legacy = _as_bool(parser.get("oidc", "enabled"), True)
        auth.mode = "oidc" if legacy else "none"
        auth.source = "legacy [oidc] enabled"
    cfg.auth = auth

    oidc = OidcConfig()
    if parser.has_section("oidc"):
        oidc.enabled = _as_bool(parser.get("oidc", "enabled", fallback="true"), True)
        oidc.issuer = parser.get("oidc", "issuer", fallback="").strip()
        oidc.client_id = parser.get("oidc", "client_id", fallback="").strip()
        oidc.client_secret = _strip_quotes(parser.get("oidc", "client_secret", fallback=""))
        oidc.client_type = parser.get("oidc", "client_type", fallback="confidential").strip().lower()
        oidc.redirect_url = parser.get("oidc", "redirect_url", fallback="").strip()
        oidc.backend_logout_url = parser.get("oidc", "backend_logout_url", fallback="").strip()
        oidc.scope = _strip_quotes(parser.get("oidc", "scope", fallback="openid profile email"))
        oidc.groups_claim = parser.get("oidc", "oidc_groups_claim", fallback="groups").strip()
        _ag = parser.get("oidc", "allowed_groups", fallback="")
        oidc.allowed_groups = [g.strip() for g in _ag.split(",") if g.strip()]
        if oidc.is_public:
            oidc.client_secret = ""
    cfg.oidc = oidc

    vnc = VncConfig()
    if parser.has_section("vnc"):
        vnc.mode = parser.get("vnc", "mode", fallback="ssh").strip().lower()
        if vnc.mode not in ("ssh", "direct"):
            vnc.mode = "ssh"
    cfg.vnc = vnc

    hosts: Dict[str, HostConfig] = {}

    # Legacy [hosts] section: name = uri  (treated as auth_type=ssh_key, default key)
    if parser.has_section("hosts"):
        for name, val in parser.items("hosts"):
            name = name.strip()
            val = val.strip()
            if name and val:
                hosts[name] = HostConfig(name=name, connection_uri=val, auth_type="ssh_key")

    # Per-host sections (new, granular format). A section wins over a legacy
    # [hosts] entry of the same name.
    for sec in parser.sections():
        if sec in _NON_HOST_SECTIONS:
            continue
        name = sec.strip()
        if not name:
            continue
        hosts[name] = HostConfig(
            name=name,
            connection_uri=parser.get(sec, "connection_uri", fallback="").strip(),
            auth_type=parser.get(sec, "auth_type", fallback="").strip().lower(),
            key_file=parser.get(sec, "key_file", fallback="").strip(),
            username=parser.get(sec, "username", fallback="").strip(),
            password=_strip_quotes(parser.get(sec, "password", fallback="")),
        )

    _validate_hosts(hosts)

    mgmt = HostManagementConfig()
    if parser.has_section("host_management"):
        sec = "host_management"
        mgmt.enabled = _as_bool(parser.get(sec, "enabled", fallback="false"), False)
        mgmt.data_dir = parser.get(sec, "data_dir", fallback="").strip() or mgmt.data_dir
        mgmt.admin_groups = [g.strip() for g in parser.get(sec, "admin_groups", fallback="").split(",") if g.strip()]
    cfg.management = mgmt
    if mgmt.enabled:
        for name, rec in host_store.load(mgmt.data_dir).items():
            if name in hosts:
                print(f"[hosts] '{name}' is defined in config.ini; ignoring the UI entry", flush=True)
                continue
            try:
                h = managed_host(rec, mgmt.data_dir)
                _validate_hosts({name: h})
            except (ConfigError, KeyError, TypeError) as e:
                print(f"[hosts] skipping UI host '{name}': {e}", flush=True)
                continue
            hosts[name] = h

    cfg.hosts = hosts
    return cfg


def managed_host(rec: dict, data_dir: str) -> HostConfig:
    """HostConfig for a record from hosts.json."""
    h = HostConfig(
        name=rec["name"],
        connection_uri=host_store.uri_for(rec),
        auth_type=host_store.auth_type_for(rec),
        username=rec.get("username", "") if rec["kind"] == "tcp-sasl" else "",
        password=rec.get("password", ""),
        managed=True,
    )
    if rec["kind"] == "ssh":
        h.ssh_dir = data_dir
        h.key_file = str(Path(data_dir) / "keys" / rec.get("key", "webvirt"))
    return h


def _apply_auth_env(cfg: Config) -> None:
    """AUTH_MODE (or the legacy OIDC_ENABLED) overrides the file's auth mode."""
    env_mode = (os.environ.get("AUTH_MODE") or "").strip().lower()
    env_legacy = (os.environ.get("OIDC_ENABLED") or "").strip()
    if env_mode:
        cfg.auth.mode = env_mode
        cfg.auth.source = "AUTH_MODE env"
    elif env_legacy:
        cfg.auth.mode = "oidc" if _as_bool(env_legacy, True) else "none"
        cfg.auth.source = "legacy OIDC_ENABLED env"


def _validate_auth(cfg: Config) -> None:
    """The auth mode must be set explicitly, and the chosen mode must be complete."""
    a = cfg.auth
    if not a.mode:
        raise ConfigError(
            "Authentication mode is not set — refusing to start.\n"
            "  Add to config.ini:\n"
            "    [auth]\n"
            "    mode = oidc    ; or: local | none\n"
            "  (or set the AUTH_MODE environment variable)."
        )
    if a.mode not in _AUTH_MODES:
        raise ConfigError(f"Invalid auth mode '{a.mode}' (must be one of: oidc, local, none).")
    errors: List[str] = []
    if a.mode == "local":
        if not a.local_username:
            errors.append("[auth] mode=local requires 'username'")
        if not a.local_password_hash:
            errors.append(
                "[auth] mode=local requires 'password_hash' "
                "(generate one with: python -m app.hashpw)"
            )
        else:
            from .passwords import is_valid_hash
            if not is_valid_hash(a.local_password_hash):
                errors.append(
                    "[auth] 'password_hash' is not a valid scrypt hash "
                    "(generate one with: python -m app.hashpw)"
                )
    if a.mode == "oidc":
        o = cfg.oidc
        for key, val in (("issuer", o.issuer), ("client_id", o.client_id), ("redirect_url", o.redirect_url)):
            if not val:
                errors.append(f"[auth] mode=oidc requires [oidc] '{key}'")
        if not o.is_public and not o.client_secret:
            errors.append("[oidc] client_type=confidential requires 'client_secret'")
    if errors:
        raise ConfigError(
            "Auth configuration error(s) — refusing to start:\n"
            + "\n".join("  - " + e for e in errors)
        )
    # Keep the old flag in step so code that reads cfg.oidc.enabled still works.
    cfg.oidc.enabled = a.mode == "oidc"


_DEFAULT_PATH = os.environ.get(
    "CONFIG_PATH",
    "/app/config.ini" if Path("/app/config.ini").exists() else str(Path(__file__).resolve().parent.parent / "config.ini"),
)

store = ConfigStore(_DEFAULT_PATH)


def get_config() -> Config:
    return store.get()


def reload_config() -> Config:
    return store.reload()
