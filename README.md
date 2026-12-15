# Webvirt — a web-based virt-manager

A containerized web app that does what `virt-manager` does, but in the browser:

- **Backend**: Python + FastAPI with libvirt-python. Reaches each hypervisor over
  `qemu+ssh`, `qemu+tcp` (SASL or no auth), or the local libvirt socket
  (`qemu:///system`).
- **Frontend**: React + TypeScript (Vite), with **noVNC** for VM consoles.
- **VNC**: a WebSocket-to-VNC proxy inside the backend, on the same port as the
  UI — no websockify, no second port.
- **Auth**: chosen explicitly with **`[auth] mode`** — `oidc` (your IdP),
  `local` (one username + password), or `none` (trusted internal networks).
  The app refuses to start if the mode is not set.
- **Config**: a **single INI file**, no database. Reloadable via `SIGHUP` or
  `POST /api/config/reload`. Hosts can optionally also be added in the web UI.
- **One dashboard.** No separate admin panel, no snapshots/migration, and no management
  of storage pools or networks (the new-VM wizard only uses the ones the host
  already has).

---

## Features (exactly what's implemented)

- Host list with reachability status (probed via libvirt).
- **Add, edit and remove hosts** in the UI (off by default, see
  [Adding hosts in the web UI](#adding-hosts-in-the-web-ui)).
- Per-host VM (domain) list with live power state.
- **All VMs** view: every host's VMs in one list with a Host column, sorting
  on every column, a host filter and a name search.
- Per-VM actions: **power on**, **power off** (hard), **soft shutdown** (ACPI),
  **hard reset** (force reboot), **soft reboot** (ACPI), and **open VNC console**.
- **VM details** (click a VM name): grouped like virt-manager's hardware view —
  overview, OS/firmware and boot order, CPU, memory, features, clock, disks
  (with sizes), network cards (with IP addresses from DHCP leases, the guest
  agent or ARP) and other devices. Passwords are never shown here.
- **New-VM wizard** (like virt-manager's "New VM"):
  - **Operating system** from the **libosinfo** database (the same one
    virt-manager uses, bundled in the image), grouped by vendor; end-of-life
    systems are hidden unless you ask for them. The OS sets the hardware
    defaults the way virt-manager does: Q35 or i440FX, VirtIO / SATA / IDE
    disk bus, NIC model, and for Windows a local-time clock and Hyper-V
    features.
  - **Install from** an ISO in a storage pool, an existing disk image (import),
    PXE, or nothing.
  - **CPU and memory**: vCPUs, optional **topology** (sockets × cores ×
    threads) and the **CPU model** — `host-passthrough`, `host-model` or a named
    model the host supports (from `virsh domcapabilities`). BIOS or UEFI (when
    the host has OVMF).
  - **Storage**: a new volume in one of the host's storage pools, an existing
    volume, or no disk.
  - **Network**: one of the host's libvirt networks (`virsh net-list`), or none.
  - **Review** shows the generated XML before anything is created. Nothing is
    pre-selected, and options the host can't offer (e.g. no storage pools) are
    greyed out.
- **XML editor** (`virsh edit`): edit a VM's persistent definition; libvirt's
  error is shown if it rejects the XML, and your text stays in the editor.
- **Define a new VM from XML** (`virsh define`) — paste or upload a file.
- **Export XML** (`virsh dumpxml`) — download the live definition.
- Live VM statistics — **CPU, RAM, Disk, Network** — via libvirt
  (`dom.info`, `dom.memoryStats`, `dom.blockStats`, `dom.interfaceStats`).
  Cumulative counters are returned by the server; **rates are computed
  client-side**, and **the frontend alone controls the polling cadence**
  (minimum 10 s, default 30 s, no server-side scheduler). Rates appear about
  2 seconds after the window opens.
- **Console**: Ctrl+Alt+Del, **Fit** (scaled to the window, follows resizes) or
  **1:1** (real size, scrolls when the window is smaller), maximize,
  fullscreen, and **Detach** — the console in its own browser window (allow
  pop-ups for the Webvirt site).
- Light and dark theme.

---

## Screenshots (demo data)

**All VMs — every host in one list**

| Light | Dark |
| --- | --- |
| ![All VMs, light theme](screenshot-all-vms-light.jpeg) | ![All VMs, dark theme](screenshot-all-vms-dark.jpeg) |

**One host of several**

| Light | Dark |
| --- | --- |
| ![Single host, light theme](screenshot-host-light.jpeg) | ![Single host, dark theme](screenshot-host-dark.jpeg) |

---

## Architecture

Webvirt is **one container, one process, one port** (8000 by default). The
FastAPI backend serves the React app, the REST API and the VNC WebSocket; it
talks to every hypervisor through libvirt.

```
                          ┌──────────────── Webvirt container ────────────────┐
 Browser                  │  FastAPI (uvicorn, 1 worker)                      │
 ┌──────────────────┐     │                                                   │
 │ React SPA        │─────┼─▶ auth middleware ([auth] mode: oidc|local|none)  │
 │ noVNC client     │ HTTP│     ├─ /             static React build           │
 └──────────────────┘  +WS│     ├─ /api/*        REST: hosts, VMs, actions,   │
                          │     │                stats, details, XML,         │
                          │     │                new-VM wizard                │
                          │     ├─ /api/admin/*  add/edit/remove hosts        │
                          │     ├─ /login …      OIDC or local sign-in        │
                          │     └─ /vnc/ws/{t}   WebSocket ⇄ TCP pump         │
                          │                                                   │
                          │  libvirt-python ── one connection per host        │
                          │  osinfo-db      ── OS list for the wizard         │
                          │                                                   │
                          │  config.ini (read-only) ── hosts, auth, VNC       │
                          │  data/ (optional)       ── UI hosts, SSH key,     │
                          │                            known_hosts            │
                          └────────┬─────────────────────┬────────────────────┘
                                   │ libvirt RPC         │ VNC (RFB)
                                   ▼                     ▼
                        KVM hosts: libvirtd ──▶ QEMU ──▶ VNC :5900+N
```

### Connecting to libvirt

Every host (a `[section]` in `config.ini`, or one added in the UI) uses one transport:

| `connection_uri`  | `auth_type`      | How it connects |
|-------------------|------------------|-----------------|
| `qemu+ssh://…`    | `ssh_key`        | libvirt runs `ssh` to the host. The key comes from the mounted `~/.ssh`, or from `key_file` (loaded into an in-container ssh-agent). The host key must be in `known_hosts`. |
| `qemu+tcp://…`    | `sasl` or `none` | libvirt's TCP port (16509). `sasl` sends `username` / `password` from the config. |
| `qemu:///system`  | `none`           | The local libvirt socket — Webvirt runs **on the hypervisor itself** (mount `/run/libvirt`, use `network_mode: host`). |

For SSH hosts added in the UI, the key and `known_hosts` come from `data/`
instead of `~/.ssh` (see [Adding hosts in the web UI](#adding-hosts-in-the-web-ui)).

The browser builds the **All VMs** view by asking each reachable host for its
VM list; there is no separate backend aggregation.

Connections are opened on first use, kept in a pool (one per host) and
re-opened if they drop.

### VNC console

1. The browser calls `POST /api/hosts/{host}/vms/{vm}/vnc`.
2. The backend reads the VM's VNC port and listen address from its live XML,
   checks that a VNC server answers (`RFB` greeting), and returns a random
   token. With auth enabled the token only works for your session.
3. noVNC opens `/vnc/ws/{token}` on the same origin; the backend pumps bytes
   between that WebSocket and the VNC port.

How the backend reaches the VNC port depends on the host:

| Host            | VNC path |
|-----------------|----------|
| `qemu+ssh`      | **SSH tunnel** per session (`ssh -N -L`), so VNC can stay on the host's `127.0.0.1`. With `[vnc] mode = direct`: straight to `host:port` instead. |
| `qemu+tcp`      | **Direct** to `host:port` — the VM's VNC must listen on a reachable address, not `127.0.0.1`. |
| `qemu:///system`| **Direct** to the port on this machine (`127.0.0.1` works). |

A token can be reused to reconnect; after 10 idle minutes the session (and its
tunnel) is closed.

### State

There is no database. Configuration is the INI file (plus, if host management
is on, `data/hosts.json` and Webvirt's SSH files); login sessions and VNC
sessions are kept **in memory**, which is why uvicorn runs with one worker. A
restart or redeploy logs everyone out.

---

## Configuration — single INI file

See [`backend/config.ini.example`](backend/config.ini.example). Key points:

```ini
[auth]
mode = oidc                                      ; MANDATORY: oidc | local | none

[oidc]                                           ; used only when mode = oidc
issuer = https://keycloak.example.com/realms/example
client_id = my-client-id
client_secret = my-client-secret                 ; OMIT entirely for public (PKCE) clients
client_type = confidential                         ; or "public"
redirect_url = https://webvirt.example.com/oauth2/callback ; used verbatim — never derived from the Host header
backend_logout_url = https://keycloak.example.com/realms/example/protocol/openid-connect/logout
scope = "openid profile email"                    ; read from config, never hardcoded
oidc_groups_claim = groups                        ; parsed from the ID token / userinfo

# Group-based access control (optional). Comma-separated group names.
#   empty/missing = allow all authenticated users (default, backward compatible)
#   non-empty     = user must be in at least one listed group; if the IdP
#                   returns NO groups claim at all, login is DENIED (fail closed)
# Denied attempts are logged: [auth] DENY user=... groups=... allowed_groups=...
allowed_groups = Admins, DevOps, Infrastructure

# Hosts — each host is its own [section] for granular transport/auth control.
# Mandatory: connection_uri + auth_type (ssh_key | sasl | none).
#   ssh_key (qemu+ssh): key_file optional (omit = default mapped key)
#   sasl    (qemu+tcp): username + password required (else the app won't start)
#   none    (qemu+tcp): plain TCP; username/password ignored
[node03]
connection_uri = qemu+ssh://192.168.1.110/system
auth_type = ssh_key
key_file = ~/.ssh/id_rsa

[node02]
connection_uri = qemu+tcp://192.168.1.111/system
auth_type = sasl
username = admin
password = MySecretPassword123

# Webvirt running on the hypervisor itself (see "Running on a hypervisor"):
# [local]
# connection_uri = qemu:///system
# auth_type = none

# VNC console connection mode (global override for qemu+ssh hosts):
#   ssh (default) — per-session SSH tunnel to the host (uses the host's key_file
#                   if set). Best when Webvirt is NOT on the same network as the
#                   KVM host (NAT/firewall).
#   direct        — skip the tunnel, connect straight to <host>:<vnc port>. Use
#                   when Webvirt is on the same LAN. REQUIRES the VM's VNC to
#                   listen on a reachable address (0.0.0.0 or a host LAN IP),
#                   not 127.0.0.1. (qemu+tcp and local hosts always use direct.)
[vnc]
mode = ssh
```

### OIDC behaviour

- **Discovery-driven**: `{issuer}/.well-known/openid-configuration` resolves the
  authorization, token, userinfo, and end-session endpoints — nothing Keycloak-specific.
- **`redirect_url` is verbatim** — never constructed from the request Host header;
  must match the IdP-registered URI byte-for-byte. The backend callback route is
  the path of `redirect_url` (e.g. `/oauth2/callback`).
- **Confidential client**: standard Authorization Code + `client_secret` in the
  token exchange (server-side only).
- **Public client**: Authorization Code + **PKCE (S256)**; no secret anywhere.
- **State** is validated (CSRF); for public clients the **PKCE `code_verifier`**
  is stored server-side (keyed by `state`) and sent in the token exchange.
- **State is bound to the browser** with a short-lived `HttpOnly` cookie, so a
  callback started in another browser is rejected (login CSRF).
- **The ID token is verified**: signature against the IdP's JWKS (`jwks_uri`
  from discovery; asymmetric algorithms only — `none` and `HS*` are refused),
  `iss` = the configured issuer, `aud` = `client_id`, `exp`/`iat` (60 s clock
  skew), and a per-login **`nonce`**. Groups and the username come only from the
  verified token (or from userinfo when its `sub` matches).
- **Login errors are generic in the browser** ("Sign-in failed" / "Access
  denied", without IdP error text or the allowed group names). The details are
  in the container log: `[auth] OIDC login FAILED: ...` and `[auth] DENY ...`.

#### What `redirect_url` and `backend_logout_url` are, and what to put in them

`redirect_url` and `backend_logout_url` are **just example hostnames** in this file
(`webvirt.example.com`, `keycloak.example.com`) — replace them with the real
addresses of **your** Webvirt instance and **your** IdP.

- **`redirect_url`** — the exact URL the IdP redirects the browser back to after
  login. It is the public address users hit Webvirt at, with the fixed
  `/oauth2/callback` path, and it **must match byte-for-byte** the redirect URI
  registered on the IdP client. Use whatever scheme/host/port your deployment
  actually exposes:

  - Webvirt running directly (no reverse proxy), reached by your host's IP+port
    (replace `192.168.1.1` with **your own** host IP/FQDN):
    ```
    redirect_url = http://192.168.1.1:8000/oauth2/callback
    ```
  - Webvirt behind a reverse proxy / FQDN with TLS
    (replace `webvirt.example.com` with **your own** FQDN):
    ```
    redirect_url = https://webvirt.example.com/oauth2/callback
    ```

  Notes:
  - **The host / IP / FQDN must be your own** — `192.168.1.1` and
    `webvirt.example.com` above are just placeholders. Use whatever address
    your users actually type to reach Webvirt.
  - `http://` vs `https://` matters — it must match how the IdP will call you
    back (use `https://` when behind a TLS-terminating reverse proxy; `http://`
    for a direct, no-TLS deployment like the IP example above).
  - The host:port is your **public** address, not the container's internal one.
    E.g. `docker run -p 8000:8000` reached on your host IP (e.g. `192.168.1.1`) →
    `http://192.168.1.1:8000/oauth2/callback`.
  - The path is always `/oauth2/callback` (the backend callback route).

- **`backend_logout_url`** — the IdP's RP-initiated-logout endpoint. It's a
  **fallback** used only if the OIDC discovery document does not expose an
  `end_session_endpoint` (most do, including Keycloak). For Keycloak it's:
  ```
  backend_logout_url = https://keycloak.example.com/realms/example/protocol/openid-connect/logout
  ```
  On logout the app sends `id_token_hint` + `post_logout_redirect_uri` (derived
  from the **origin** of `redirect_url`), so after the IdP logs the user out it
  sends them back to Webvirt — which immediately re-triggers the login redirect.

- **Groups claim** named by `oidc_groups_claim` is decoded from the ID token
  (falling back to userinfo) and stored in the session; exposed at `GET /api/me`.
- **Token refresh**: expired access tokens are refreshed via the refresh token
  before hitting libvirt endpoints; refresh failure → redirect to re-authenticate.
- **Logout is a real logout**: destroys the local session **and** redirects to the
  IdP `end_session_endpoint` with `id_token_hint` and `post_logout_redirect_uri`.
  Falls back to the explicit `backend_logout_url` if discovery has no end-session
  endpoint. After IdP logout the user lands back on the app, which re-triggers the
  login redirect (no login page).

### Authentication modes (`[auth] mode`)

`mode` is **mandatory**. If `config.ini` is missing, or it has no `[auth] mode`,
the app **refuses to start** and the log says what to add. The `AUTH_MODE`
environment variable overrides the file.

| mode    | What happens |
|---------|--------------|
| `oidc`  | Every request needs a session; `/login` redirects to the IdP (see above). `issuer`, `client_id`, `redirect_url` (and `client_secret` for confidential clients) are required. |
| `local` | `/login` shows a sign-in form for **one** username + password set in `config.ini`. |
| `none`  | No login at all — the dashboard is open to anyone who can reach it. A warning is printed at startup. **Only use on trusted internal networks.** |

#### Local login (`mode = local`)

```ini
[auth]
mode = local
username = admin
password_hash = scrypt$32768$8$1$...   ; never the plain password
```

Generate `password_hash` (asks for the password twice, minimum 12 characters):

```bash
docker run --rm -it webvirt python -m app.hashpw
# or without docker:  cd backend && python -m app.hashpw
```

After **5 failed attempts in 5 minutes** from one IP, that IP is locked out for
5 minutes. Failed and successful logins are logged (`[auth] local login ...`).
The session cookie is `HttpOnly`, `SameSite=Lax`, and `Secure` when the request
came over HTTPS (directly or via `X-Forwarded-Proto: https`).

#### Upgrading from `[oidc] enabled`

Older configs used `[oidc] enabled = true/false` (and `OIDC_ENABLED`). They still
work when there is no `[auth]` section — `true` means `oidc`, `false` means
`none` — and a warning is logged. Replace them with `[auth] mode`.

---

## Adding hosts in the web UI

Off by default. Enable it in `config.ini` and keep `/app/data` on a volume
(the provided `docker-compose.yml` maps `./data`):

```ini
[host_management]
enabled = true
; admin_groups = webvirt-admins   ; oidc only; empty = every signed-in user
```

- **Add host** offers SSH, TCP with SASL, TCP without auth, and the local
  socket, with a **Test connection** button. A host is saved only if it connects.
- **SSH:** add Webvirt's public key (shown in the form) to the host's
  `authorized_keys`, or paste your own passphrase-less private key. Fetch the
  host key and confirm its fingerprint; a changed key is refused until you
  confirm the new one.
- Hosts from `config.ini` stay read-only. UI hosts live in `data/hosts.json`
  (mode 0600; it holds SASL passwords), next to the SSH key and `known_hosts`.
- Anyone allowed to manage hosts can make Webvirt connect to any address, so
  with `mode = none` enable it only on a trusted network.

## Run it

### Before you start

- **Every VM needs a VNC graphics device** (`<graphics type='vnc' .../>`) for the
  console to work. SPICE-only VMs are listed and can be controlled, but have no
  console. If the VNC device has a password, the console asks for it.
- **SSH hosts from `config.ini`:** the key must be in the host's `authorized_keys`, and the
  host's key must be in your `~/.ssh/known_hosts` (run `ssh root@<host> true`
  once from the Docker host).
- **Who can do what:** there are no roles. Everyone who can sign in (or
  everyone, with `mode = none`) has full control: power actions, consoles, and
  editing or defining any VM XML, and creating VMs and volumes — like `virsh`
  as root on those hosts.
- **New-VM wizard:** disks and ISOs come from the host's **storage pools**, and
  networks from its **libvirt networks**. A host without an active pool can
  still get VMs, but only without a disk (define one with `virsh
  pool-define-as` / `pool-build` / `pool-start` first).

### With `docker compose`

```bash
cp backend/config.ini.example ./config.ini   # set [auth] mode, then your hosts
SSH_DIR=~/.ssh docker compose up -d          # builds + runs on :8000
```

The image has no built-in `config.ini`: without the mounted file the container
stops at startup with a message saying what is missing (`docker logs webvirt`).
`AUTH_MODE` in the environment overrides `[auth] mode`.

### With plain `docker`

```bash
docker build -t webvirt .
docker run -d --name webvirt \
  -p 8000:8000 \
  -v "$(pwd)/config.ini:/app/config.ini:ro" \
  -v "$HOME/.ssh:/root/.ssh:ro" \
  -v "$(pwd)/data:/app/data" \
  webvirt
```

For no login on a trusted internal network, add `-e AUTH_MODE=none` (or set
`mode = none` in the file).

### Running on a hypervisor (local libvirt)

To manage the VMs of the machine Webvirt runs on (for example an OpenStack
controller), use the local libvirt socket and the host network. Nodes whose
Docker has no bridge network need `network_mode: host` anyway.

```ini
[auth]
mode = none            ; or local / oidc

[this-host]
connection_uri = qemu:///system
auth_type = none
```

```yaml
services:
  webvirt:
    image: webvirt:latest
    container_name: webvirt
    restart: unless-stopped
    network_mode: host
    volumes:
      - ./config.ini:/app/config.ini:ro
      - /run/libvirt:/run/libvirt        # the directory, so a libvirtd restart is fine
    # listen on one IP and another port (the image default is 0.0.0.0:8000)
    command: ["python", "-m", "uvicorn", "app.main:app", "--host", "172.16.1.101", "--port", "8090", "--workers", "1"]
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://172.16.1.101:8090/healthz', timeout=4).read()"]
```

VNC then connects straight to the VM's port on this machine, even when it only
listens on `127.0.0.1`.

### Behind a reverse proxy (TLS)

Proxy everything to Webvirt, and **allow WebSocket upgrades on `/vnc/`** or the
console will not connect. Send `X-Forwarded-Proto` so the session cookie is
marked `Secure`. nginx example:

```nginx
location / {
    proxy_pass http://127.0.0.1:8000;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
}
location /vnc/ {
    proxy_pass http://127.0.0.1:8000;
    proxy_http_version 1.1;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_set_header Host $host;
    proxy_read_timeout 1h;
}
```

With `mode = oidc`, `redirect_url` must use the proxy's public `https://` address.

### Session secret (`SESSION_SECRET`, optional)

The session cookie is signed with `SESSION_SECRET`; if it is not set, a random
key is made at each start. Sessions live in memory, so a restart logs everyone
out either way — setting it is optional with the default single worker.

### Local development (no container)

```bash
# 1. backend (FastAPI, port 8000)
cd backend
pip install -r requirements.txt
pip install libvirt-python           # needs the libvirt-dev (libvirt-devel) system package
CONFIG_PATH=./config.ini python -m uvicorn app.main:app --port 8000 --reload

# 2. frontend (Vite dev server, proxies /api and /vnc to :8000)
cd frontend
bun install && bun run dev            # http://localhost:5173
```

---

## Connecting to the hypervisors

Each host section's `connection_uri` + `auth_type` decides how Webvirt reaches
libvirt on that host:

- **`qemu+ssh` + `auth_type = ssh_key`** — libvirt shells out to `ssh`.
  - `key_file` omitted → libvirt/ssh uses the **default** key from the mounted
    `~/.ssh` (the usual case; just mount `~/.ssh:/root/.ssh:ro`).
  - `key_file` set (e.g. `~/.ssh/id_rsa`) → that key is loaded into an
    in-process **ssh-agent** at startup, so both the libvirt connection and the
    VNC ssh tunnel use it (works even with a read-only `~/.ssh` mount).
  - The key must be authorized on the host's `authorized_keys`.
  - **Host keys are verified.** Every hypervisor's key must already be in the
    mounted `~/.ssh/known_hosts` — seed it once from the Docker host
    (`ssh root@node01 true`). An unknown or changed host key is refused, for
    both libvirt's connection and the VNC tunnels
    (`StrictHostKeyChecking=yes`), so nobody can impersonate a hypervisor.

- **`qemu+tcp` + `auth_type = sasl`** — libvirt connects over TCP with SASL
  auth. `username` + `password` are mandatory (the app refuses to start without
  them). The VNC console for these hosts is reached **directly** (no ssh tunnel).

- **`qemu+tcp` + `auth_type = none`** — plain, unauthenticated TCP. Use only on
  a trusted network. `username`/`password` are ignored even if present.

- **`qemu:///system` + `auth_type = none`** — the local libvirt socket, when
  Webvirt runs on the hypervisor itself (see "Running on a hypervisor").

`auth_type` is mandatory for every host; the transport/auth consistency is
enforced (`qemu+ssh` ⇒ `ssh_key`, `qemu+tcp` ⇒ `sasl`|`none`,
`qemu:///system` ⇒ `none`). A misconfigured
block aborts startup — the error names the offending `[section]`(s).

---

## API (authed unless `[auth] mode = none`)

| Method | Path                                         | Purpose                                    |
|--------|----------------------------------------------|--------------------------------------------|
| GET    | `/api/me`                                     | Current user, auth mode, groups            |
| GET    | `/healthz`, `/api/healthz`                    | Liveness (public, no details)              |
| GET    | `/api/hosts`                                  | All hosts with reachability, and whether you may manage them |
| GET    | `/api/hosts/{host}`                           | Single host detail                         |
| GET    | `/api/hosts/{host}/vms`                       | VMs (domains) with power state             |
| GET    | `/api/hosts/{host}/vms/{vm}`                  | Single VM info                             |
| GET    | `/api/hosts/{host}/vms/{vm}/stats`            | CPU / RAM / Disk / Network counters        |
| GET    | `/api/hosts/{host}/vms/{vm}/details`          | Parsed VM details (disks, NICs + IPs, devices…) |
| GET    | `/api/hosts/{host}/resources`                 | What the wizard can use: pools, networks, CPU models, UEFI |
| GET    | `/api/hosts/{host}/pools/{pool}/volumes`      | Volumes in a storage pool                  |
| GET    | `/api/osinfo`                                 | Operating systems from libosinfo, with hardware defaults |
| POST   | `/api/hosts/{host}/vms/preview`               | Validate a wizard spec → generated XML     |
| POST   | `/api/hosts/{host}/vms`                       | Create a VM from a wizard spec (creates the volume, defines, optionally starts) |
| POST   | `/api/hosts/{host}/vms/{vm}/{action}`         | `power-on`, `power-off`, `soft-shutdown`, `soft-reboot`, `hard-reset` |
| GET    | `/api/hosts/{host}/vms/{vm}/xml`              | Persistent XML (`virsh edit`); `?live=1` = live XML (`virsh dumpxml`) |
| PUT    | `/api/hosts/{host}/vms/{vm}/xml`              | Save edited XML `{xml}` (`virsh edit`)     |
| POST   | `/api/hosts/{host}/define-xml`                | Define a new VM from `{xml}` (`virsh define`) |
| POST   | `/api/hosts/{host}/vms/{vm}/vnc`              | Create a VNC session → `{token, path, mode}` |
| WS     | `/vnc/ws/{token}`                             | WebSocket-to-VNC relay (noVNC connects here) |
| POST   | `/api/config/reload`                          | Reload the INI config without restart      |
| GET    | `/api/admin/public-key`                       | Webvirt's SSH public key ¹                 |
| POST   | `/api/admin/scan`                             | A host's SSH key fingerprints ¹            |
| POST   | `/api/admin/test`                             | Try a connection without saving ¹          |
| POST   | `/api/admin/hosts`                            | Add or edit a UI host ¹                    |
| GET/DELETE | `/api/admin/hosts/{name}`                 | Read (no secrets) or remove a UI host ¹    |
| GET/POST | `/login`, `/oauth2/callback`, `/logout`     | Sign-in / sign-out (depends on auth mode)  |

¹ Only with `[host_management]` enabled (and, in OIDC mode, in `admin_groups`).

---

## Project layout

```
.
├── Dockerfile                 # multi-stage: frontend build + backend (libvirt) runtime
├── docker-compose.yml
├── backend/
│   ├── app/
│   │   ├── main.py            # FastAPI app, auth middleware, SPA serving
│   │   ├── config.py          # INI parsing + validation + reload + env overrides
│   │   ├── auth.py            # sessions, cookie, middleware, /login /callback /logout /api/me
│   │   ├── oidc.py            # discovery, PKCE, token exchange + ID token checks, logout URL
│   │   ├── passwords.py       # scrypt hashing for mode = local
│   │   ├── hashpw.py          # `python -m app.hashpw` — make a password_hash
│   │   ├── libvirt_api.py     # connection pool, host/VM/stats/actions, XML, VNC info
│   │   ├── domain_details.py  # parses domain XML for the VM details view
│   │   ├── vm_create.py       # new-VM wizard: host resources, validation, XML, create
│   │   ├── osinfo.py          # libosinfo OS list + virt-manager's hardware defaults
│   │   ├── vnc_proxy.py       # VNC sessions: SSH tunnel or direct + WS↔TCP pump
│   │   ├── ssh_agent.py       # loads per-host key_file into an ssh-agent
│   │   ├── host_admin.py      # API for adding/editing/removing hosts
│   │   ├── host_store.py      # UI hosts storage, SSH key and known_hosts
│   │   └── routes.py          # REST routes
│   ├── requirements.txt
│   └── config.ini.example
├── frontend/                  # Vite + React + TS
│   ├── src/
│   │   ├── App.tsx            # dashboard (hosts sidebar + VM table)
│   │   ├── api.ts             # typed API client
│   │   ├── components/        # HostSidebar, VmTable, VmStatsSheet, VmDetailsDialog, CreateVmWizard,
│   │   │                      # VncConsole (+ detached window), XmlEditor, DefineVmDialog, HostDialog,
│   │   │                      # UserMenu
│   │   ├── hooks/usePolling.ts
│   │   └── components/ui/      # minimal shadcn-style primitives
│   └── ...
├── screenshot-*.jpeg          # screenshots
```
