import { useEffect, useMemo, useState, type ReactNode } from "react";
import {
  Cable,
  Cpu,
  Disc,
  HardDrive,
  Info,
  Keyboard,
  MemoryStick,
  Monitor,
  Network,
  Power,
  RefreshCw,
  Settings2,
} from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Spinner } from "@/components/ui/misc";
import { api } from "@/api";
import type { VmDetails, VmDisk, VmInfo, VmNic } from "@/types";
import { cn, formatBytes, formatKiB } from "@/lib/utils";

// One entry in the left-hand list (virt-manager style: one row per device).
interface Item {
  id: string;
  label: string;
  sub?: string;
  icon: ReactNode;
  render: () => ReactNode;
}

type Row = [string, ReactNode];

function Rows({ rows }: { rows: Row[] }) {
  const shown = rows.filter(([, v]) => v !== "" && v !== null && v !== undefined && v !== false);
  if (!shown.length) return <p className="text-sm text-muted-foreground">No details.</p>;
  return (
    <dl className="grid grid-cols-[minmax(140px,max-content)_1fr] gap-x-6 gap-y-2 text-sm">
      {shown.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-muted-foreground">{k}</dt>
          <dd className="font-medium break-all">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="space-y-3">
      <h3 className="text-sm font-semibold">{title}</h3>
      {children}
    </section>
  );
}

const yesNo = (b: boolean) => (b ? "Yes" : "No");
const mono = (s: string) => (s ? <span className="font-mono text-[0.92em]">{s}</span> : "");

const BUS_LABEL: Record<string, string> = {
  virtio: "VirtIO",
  sata: "SATA",
  scsi: "SCSI",
  ide: "IDE",
  usb: "USB",
  fdc: "Floppy",
  nvme: "NVMe",
};

function diskLabel(d: VmDisk, i: number) {
  const bus = BUS_LABEL[d.bus] || d.bus.toUpperCase();
  const kind = d.device === "cdrom" ? "CD-ROM" : d.device === "floppy" ? "Floppy" : "Disk";
  return `${bus} ${kind} ${i + 1}`;
}

function DiskPanel({ d }: { d: VmDisk }) {
  return (
    <Rows
      rows={[
        ["Target device", mono(d.target)],
        ["Bus", BUS_LABEL[d.bus] || d.bus],
        ["Device type", d.device],
        ["Storage type", d.type],
        ["Source", mono(d.source) || (d.device === "cdrom" ? "Empty (no media)" : "")],
        ["Capacity", d.capacity_bytes != null ? formatBytes(d.capacity_bytes) : ""],
        ["Allocated", d.allocation_bytes != null && d.type === "file" ? formatBytes(d.allocation_bytes) : ""],
        ["Format", d.format],
        ["Cache", d.cache],
        ["I/O mode", d.io],
        ["Discard", d.discard],
        ["Read-only", yesNo(d.readonly)],
        ["Shareable", d.shareable ? "Yes" : ""],
        ["Serial", mono(d.serial)],
        ["Boot order", d.boot_order ?? ""],
        ["Address", mono(d.address)],
      ]}
    />
  );
}

function NicPanel({ n, ipSource, running }: { n: VmNic; ipSource?: string; running: boolean }) {
  const ips = n.ips.length
    ? n.ips.map((ip) => <div key={ip} className="font-mono text-[0.92em]">{ip}</div>)
    : running
      ? <span className="text-muted-foreground font-normal">Unknown (no guest agent or DHCP lease)</span>
      : "";
  return (
    <Rows
      rows={[
        ["MAC address", mono(n.mac)],
        ["IP addresses", ips],
        ["IP source", n.ips.length && ipSource ? ipSource : ""],
        ["Type", n.type],
        ["Source", mono(n.source)],
        ["Model", n.model],
        ["Host device", mono(n.target)],
        ["Link state", n.link],
        ["VLAN", n.vlan.join(", ")],
        ["Virtual port", n.virtualport],
        ["MTU", n.mtu ?? ""],
        ["Boot order", n.boot_order ?? ""],
        ["Address", mono(n.address)],
      ]}
    />
  );
}

// Generic panel for the "other" device groups (graphics, video, input, ...).
const DEVICE_GROUPS: { key: string; label: string; icon: ReactNode }[] = [
  { key: "graphics", label: "Display", icon: <Monitor className="h-4 w-4" /> },
  { key: "video", label: "Video", icon: <Monitor className="h-4 w-4" /> },
  { key: "sound", label: "Sound", icon: <Settings2 className="h-4 w-4" /> },
  { key: "input", label: "Input", icon: <Keyboard className="h-4 w-4" /> },
  { key: "serial", label: "Serial / console", icon: <Cable className="h-4 w-4" /> },
  { key: "channels", label: "Channels", icon: <Cable className="h-4 w-4" /> },
  { key: "hostdev", label: "Host devices (passthrough)", icon: <Cable className="h-4 w-4" /> },
  { key: "filesystems", label: "Filesystems", icon: <HardDrive className="h-4 w-4" /> },
  { key: "tpm", label: "TPM", icon: <Settings2 className="h-4 w-4" /> },
  { key: "rng", label: "RNG", icon: <Settings2 className="h-4 w-4" /> },
  { key: "watchdog", label: "Watchdog", icon: <Settings2 className="h-4 w-4" /> },
  { key: "memballoon", label: "Memory balloon", icon: <MemoryStick className="h-4 w-4" /> },
  { key: "usb redirection", label: "USB redirection", icon: <Cable className="h-4 w-4" /> },
  { key: "controllers", label: "Controllers", icon: <Settings2 className="h-4 w-4" /> },
];

const FIELD_LABEL: Record<string, string> = {
  vram_kib: "VRAM",
  autoport: "Auto port",
  password: "Password",
};

function DeviceGroupPanel({ items }: { items: Record<string, string | number>[] }) {
  return (
    <div className="space-y-5">
      {items.map((it, i) => (
        <div key={i} className={cn(i > 0 && "pt-5 border-t")}>
          <Rows
            rows={Object.entries(it).map(([k, v]) => [
              FIELD_LABEL[k] || k.charAt(0).toUpperCase() + k.slice(1).replace(/_/g, " "),
              k === "vram_kib" ? formatKiB(Number(v)) : String(v),
            ])}
          />
        </div>
      ))}
    </div>
  );
}

function buildItems(d: VmDetails): Item[] {
  const o = d.overview;
  const running = o.state === "running";
  const items: Item[] = [
    {
      id: "overview",
      label: "Overview",
      icon: <Info className="h-4 w-4" />,
      render: () => (
        <div className="space-y-6">
          <Section title="Basic details">
            <Rows
              rows={[
                ["Name", o.name],
                ["UUID", mono(o.uuid)],
                ["State", o.state],
                ["Title", o.title],
                ["Description", o.description],
                ["Autostart", yesNo(o.autostart)],
                ["Persistent", yesNo(o.persistent)],
              ]}
            />
          </Section>
          <Section title="Hypervisor details">
            <Rows
              rows={[
                ["Hypervisor", o.hypervisor.toUpperCase()],
                ["Architecture", o.arch],
                ["Machine type", mono(o.machine)],
                ["Chipset", o.chipset],
                ["Firmware", d.firmware.type],
                ["Emulator", mono(o.emulator)],
                ["Host", d.host],
              ]}
            />
          </Section>
        </div>
      ),
    },
    {
      id: "cpu",
      label: "CPUs",
      sub: `${d.cpu.vcpus} vCPU`,
      icon: <Cpu className="h-4 w-4" />,
      render: () => (
        <Rows
          rows={[
            ["vCPUs (max)", d.cpu.vcpus],
            ["vCPUs (current)", d.cpu.current ?? ""],
            ["CPU mode", d.cpu.mode],
            ["CPU model", d.cpu.model],
            ["Sockets", d.cpu.sockets ?? ""],
            ["Dies", d.cpu.dies ?? ""],
            ["Cores", d.cpu.cores ?? ""],
            ["Threads", d.cpu.threads ?? ""],
            ["Placement", d.cpu.placement],
            ["Pinned", d.cpu.pinned ? "Yes" : ""],
            ["NUMA cells", d.cpu.numa_cells || ""],
          ]}
        />
      ),
    },
    {
      id: "memory",
      label: "Memory",
      sub: formatKiB(d.memory.max_kib),
      icon: <MemoryStick className="h-4 w-4" />,
      render: () => (
        <Rows
          rows={[
            ["Maximum", formatKiB(d.memory.max_kib)],
            ["Current allocation", formatKiB(d.memory.current_kib)],
            ["Hugepages", d.memory.hugepages ? "Yes" : ""],
            ["Shared memory", d.memory.shared ? "Yes" : ""],
          ]}
        />
      ),
    },
    {
      id: "boot",
      label: "Boot options",
      sub: d.firmware.type,
      icon: <Power className="h-4 w-4" />,
      render: () => (
        <div className="space-y-6">
          <Section title="Boot">
            <Rows
              rows={[
                [
                  "Boot order",
                  d.boot.order.length ? (
                    <ol className="list-decimal pl-5 space-y-0.5">
                      {d.boot.order.map((b) => (
                        <li key={b}>{b}</li>
                      ))}
                    </ol>
                  ) : (
                    ""
                  ),
                ],
                ["Boot menu", d.boot.menu === "yes" ? "Enabled" : d.boot.menu === "no" ? "Disabled" : ""],
                ["Direct kernel", mono(d.boot.kernel)],
              ]}
            />
          </Section>
          <Section title="Firmware">
            <Rows
              rows={[
                ["Type", d.firmware.type],
                ["Secure Boot", d.firmware.secure_boot === "yes" ? "Enabled" : d.firmware.secure_boot === "no" ? "Disabled" : ""],
                ["Loader", mono(d.firmware.loader)],
                ["NVRAM", mono(d.firmware.nvram)],
              ]}
            />
          </Section>
          <Section title="On events">
            <Rows
              rows={[
                ["On power off", d.boot.on_poweroff],
                ["On reboot", d.boot.on_reboot],
                ["On crash", d.boot.on_crash],
                ["Clock", d.clock],
                ["Features", d.features.join(", ")],
              ]}
            />
          </Section>
        </div>
      ),
    },
  ];

  d.disks.forEach((disk, i) =>
    items.push({
      id: `disk-${i}`,
      label: diskLabel(disk, i),
      sub: disk.capacity_bytes != null ? formatBytes(disk.capacity_bytes) : disk.target,
      icon: disk.device === "cdrom" ? <Disc className="h-4 w-4" /> : <HardDrive className="h-4 w-4" />,
      render: () => <DiskPanel d={disk} />,
    })
  );

  d.nics.forEach((nic, i) =>
    items.push({
      id: `nic-${i}`,
      label: `NIC ${nic.mac.slice(-8)}`,
      sub: nic.ips[0]?.split("/")[0] || nic.source,
      icon: <Network className="h-4 w-4" />,
      render: () => <NicPanel n={nic} ipSource={d.ip_source} running={running} />,
    })
  );

  for (const g of DEVICE_GROUPS) {
    const list = d.devices[g.key];
    if (!list?.length) continue;
    items.push({
      id: `dev-${g.key}`,
      label: g.label,
      sub: list.length > 1 ? `${list.length} devices` : String(list[0].type || list[0].model || ""),
      icon: g.icon,
      render: () => <DeviceGroupPanel items={list} />,
    });
  }
  return items;
}

export function VmDetailsDialog({
  host,
  vm,
  open,
  onOpenChange,
}: {
  host: string;
  vm: VmInfo | null;
  open: boolean;
  onOpenChange: (v: boolean) => void;
}) {
  const [data, setData] = useState<VmDetails | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [selected, setSelected] = useState("overview");

  async function load() {
    if (!vm) return;
    setLoading(true);
    setError("");
    try {
      setData(await api.details(host, vm.name));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    if (open && vm) {
      setData(null);
      setSelected("overview");
      load();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, host, vm?.name]);

  const items = useMemo(() => (data ? buildItems(data) : []), [data]);
  const current = items.find((i) => i.id === selected) || items[0];

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-5xl w-[96vw] h-[85vh] p-0 overflow-hidden gap-0 flex flex-col">
        <DialogHeader className="px-5 py-3 border-b shrink-0 flex-row items-center gap-3 space-y-0">
          <DialogTitle className="flex items-center gap-2 text-base">
            <Info className="h-5 w-5 text-emerald-600" />
            {vm?.name}
            <span className="text-muted-foreground font-normal text-sm">· {host}</span>
          </DialogTitle>
          <DialogDescription className="sr-only">Virtual machine details</DialogDescription>
          <Button size="sm" variant="outline" className="ml-auto mr-8 h-8" onClick={load} disabled={loading}>
            <RefreshCw className={cn("h-3.5 w-3.5 mr-1", loading && "animate-spin")} /> Refresh
          </Button>
        </DialogHeader>

        {error ? (
          <div className="p-6 text-sm text-destructive">Could not load details: {error}</div>
        ) : !data ? (
          <div className="flex-1 flex items-center justify-center">
            <Spinner className="h-6 w-6 text-muted-foreground" />
          </div>
        ) : (
          <div className="flex-1 min-h-0 grid grid-cols-[240px_1fr]">
            <nav className="border-r overflow-y-auto py-2 bg-muted/30">
              {items.map((it) => (
                <button
                  key={it.id}
                  onClick={() => setSelected(it.id)}
                  className={cn(
                    "w-full text-left px-4 py-2 flex items-start gap-2.5 text-sm hover:bg-muted transition-colors",
                    current?.id === it.id && "bg-muted font-medium"
                  )}
                >
                  <span className="mt-0.5 text-muted-foreground">{it.icon}</span>
                  <span className="min-w-0">
                    <span className="block truncate">{it.label}</span>
                    {it.sub && <span className="block truncate text-[12px] text-muted-foreground">{it.sub}</span>}
                  </span>
                </button>
              ))}
            </nav>
            <div className="overflow-y-auto p-6">
              {current && (
                <>
                  <h2 className="text-lg font-semibold mb-4">{current.label}</h2>
                  {current.render()}
                </>
              )}
            </div>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
