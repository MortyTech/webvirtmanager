export type VmState = "running" | "blocked" | "paused" | "shutdown" | "stopped" | "crashed" | "suspended" | "no state" | "unknown";

export interface MeResponse {
  auth_enabled: boolean;
  auth_mode?: "oidc" | "local" | "none";
  username?: string;
  groups?: string[];
  detail?: string;
}

export interface HostForm {
  name: string;
  kind: "ssh" | "tcp-sasl" | "tcp-none" | "local";
  address: string;
  port: string;
  username: string;
  password: string;
  private_key: string;
}

export interface HostKeyScan {
  status: "trusted" | "new" | "changed";
  keys: { type: string; fingerprint: string }[];
}

export interface HostTestResult {
  hostname: string;
  libvirt_version: string;
  vms: number;
}

export interface HostStatus {
  managed?: boolean;
  host: string;
  uri?: string;
  reachable: boolean;
  hostname?: string;
  cpu_model?: string;
  cpus?: number;
  mhz?: number;
  memory_kib?: number;
  nodes?: number;
  sockets?: number;
  cores_per_socket?: number;
  threads_per_core?: number;
  total_vms?: number;
  active_vms?: number;
  error?: string;
}

export interface VmInfo {
  name: string;
  uuid: string;
  state_code: number;
  state: VmState;
  vcpu: number;
  max_memory_kib: number;
  memory_kib: number;
  cpu_time_ns: number;
  autostart: boolean;
  persistent: boolean;
}

/** A VM plus the host it lives on. */
export type VmRow = VmInfo & { host: string };

export interface DiskStat {
  device: string;
  rd_req?: number;
  wr_req?: number;
  rd_bytes?: number;
  wr_bytes?: number;
  errs?: number;
  capacity_bytes?: number;
  allocation_bytes?: number;
}

export interface NetStat {
  device: string;
  rx_bytes: number;
  rx_packets: number;
  rx_errs: number;
  rx_drops: number;
  tx_bytes: number;
  tx_packets: number;
  tx_errs: number;
  tx_drops: number;
}

export interface VmStats {
  host: string;
  vm: string;
  state: VmState;
  vcpu: number;
  max_memory_kib: number;
  memory_kib: number;
  cpu_time_ns: number;
  memory_stats: Record<string, number>;
  disks: DiskStat[];
  net: NetStat[];
}

export interface VncSession {
  token: string;
  path: string;
  vnc_port: number;
}

export interface ActionResult {
  ok: boolean;
  state: VmState;
}

// ---- VM details (GET /api/hosts/{host}/vms/{vm}/details) -------------------
export interface VmDisk {
  target: string;
  bus: string;
  device: string; // disk | cdrom | floppy | lun
  type: string; // file | block | network | volume | dir
  source: string;
  format: string;
  cache: string;
  io: string;
  discard: string;
  readonly: boolean;
  shareable: boolean;
  serial: string;
  boot_order: number | null;
  address: string;
  capacity_bytes?: number;
  allocation_bytes?: number;
  physical_bytes?: number;
}

export interface VmNic {
  mac: string;
  type: string;
  source: string;
  model: string;
  target: string;
  link: string;
  mtu: number | null;
  vlan: string[];
  virtualport: string;
  boot_order: number | null;
  address: string;
  ips: string[];
}

export interface VmDetails {
  host: string;
  ip_source?: string;
  overview: {
    name: string;
    uuid: string;
    title: string;
    description: string;
    hypervisor: string;
    arch: string;
    os_type: string;
    machine: string;
    chipset: string;
    emulator: string;
    state: VmState;
    id: number | null;
    persistent: boolean;
    autostart: boolean;
  };
  firmware: { type: string; loader: string; nvram: string; secure_boot: string };
  boot: {
    order: string[];
    source: string;
    menu: string;
    kernel: string;
    on_poweroff: string;
    on_reboot: string;
    on_crash: string;
  };
  cpu: {
    vcpus: number;
    current: number | null;
    placement: string;
    mode: string;
    model: string;
    sockets: number | null;
    dies: number | null;
    cores: number | null;
    threads: number | null;
    pinned: boolean;
    numa_cells: number;
  };
  memory: { max_kib: number; current_kib: number; used_kib?: number; hugepages: boolean; shared: boolean };
  features: string[];
  clock: string;
  disks: VmDisk[];
  nics: VmNic[];
  devices: Record<string, Record<string, string | number>[]>;
}

// ---- New-VM wizard -----------------------------------------------------------
export interface HostResources {
  host: string;
  arch: string;
  host_memory_mib: number;
  host_cpus: number;
  uefi_available: boolean;
  cpu: { modes: string[]; models: string[]; host_model: string };
  hyperv_features: string[];
  pools: { name: string; type: string; active: boolean; path: string; capacity_bytes: number; available_bytes: number }[];
  networks: { name: string; active: boolean; bridge: string }[];
  transport: string;
}

export interface OsHardware {
  machine: "q35" | "pc";
  disk_bus: "virtio" | "sata" | "scsi" | "ide";
  disk_buses: ("virtio" | "sata" | "scsi" | "ide")[];
  nic: "virtio" | "e1000e" | "e1000" | "rtl8139";
  windows: boolean;
  clock: string;
}

export interface OsEntry {
  id: string; // libosinfo short-id, or "generic"
  name: string;
  vendor: string;
  family: string;
  release: string;
  eol: boolean;
  aliases: string[];
  hw: OsHardware;
}

export interface PoolVolume {
  name: string;
  path: string;
  capacity_bytes: number;
}

export interface NewVmSpec {
  name: string;
  os: string;
  vcpus: number;
  memory_mib: number;
  firmware: "bios" | "uefi";
  cpu: {
    mode: "host-passthrough" | "host-model" | "custom";
    model?: string;
    topology?: { sockets: number; cores: number; threads: number } | null;
  };
  install: { type: "iso" | "import" | "pxe" | "none"; iso_pool?: string; iso_volume?: string };
  disk: {
    mode: "new" | "existing" | "none";
    pool?: string;
    volume?: string;
    size_gib?: number;
    format?: "qcow2" | "raw";
    bus: "virtio" | "sata" | "scsi" | "ide";
  };
  network: { type: "network" | "none"; source?: string; model: "virtio" | "e1000e" | "e1000" | "rtl8139" };
  start: boolean;
}
