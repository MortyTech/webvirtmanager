import { useEffect, useMemo, useState, type ReactNode } from "react";
import {
  Check,
  ChevronLeft,
  ChevronRight,
  Cpu,
  Disc,
  HardDrive,
  Network,
  Plus,
  Server,
  Sparkles,
} from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Spinner } from "@/components/ui/misc";
import { toast } from "@/components/ui/toast";
import { api, ApiError } from "@/api";
import type { HostResources, NewVmSpec, OsEntry, PoolVolume } from "@/types";
import { cn, formatBytes } from "@/lib/utils";

const STEPS = [
  { title: "Name & install", icon: <Disc className="h-4 w-4" /> },
  { title: "CPU & memory", icon: <Cpu className="h-4 w-4" /> },
  { title: "Storage", icon: <HardDrive className="h-4 w-4" /> },
  { title: "Network", icon: <Network className="h-4 w-4" /> },
  { title: "Review", icon: <Check className="h-4 w-4" /> },
];

const NAME_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$/;

// ---- small form helpers -------------------------------------------------------

function Field({ label, hint, children }: { label: string; hint?: ReactNode; children: ReactNode }) {
  return (
    <label className="block space-y-1.5">
      <span className="text-sm font-medium">{label}</span>
      {children}
      {hint && <span className="block text-[12px] text-muted-foreground">{hint}</span>}
    </label>
  );
}

function NativeSelect(props: React.SelectHTMLAttributes<HTMLSelectElement>) {
  return (
    <select
      {...props}
      className={cn(
        "flex h-9 w-full rounded-md border border-input bg-background px-3 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50",
        props.className
      )}
    />
  );
}

function Choice({
  checked,
  onSelect,
  title,
  desc,
  disabled,
}: {
  checked: boolean;
  onSelect: () => void;
  title: string;
  desc?: string;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onSelect}
      className={cn(
        "w-full text-left rounded-lg border px-4 py-3 transition-colors disabled:opacity-50 disabled:cursor-not-allowed",
        checked ? "border-emerald-600 bg-emerald-600/5 ring-1 ring-emerald-600" : "hover:bg-muted"
      )}
    >
      <div className="flex items-center gap-2 text-sm font-medium">
        <span
          className={cn(
            "h-4 w-4 rounded-full border flex items-center justify-center",
            checked && "border-emerald-600"
          )}
        >
          {checked && <span className="h-2 w-2 rounded-full bg-emerald-600" />}
        </span>
        {title}
      </div>
      {desc && <div className="text-[12px] text-muted-foreground mt-1 pl-6">{desc}</div>}
    </button>
  );
}

// Pick a volume from one of the host's storage pools (virsh pool-list / vol-list).
/** Searchable list of operating systems from libosinfo, like virt-manager's
 * "Choose the operating system you are installing" box. */
function OsPicker({
  list,
  value,
  onChange,
}: {
  list: OsEntry[] | null;
  value: string;
  onChange: (os: OsEntry) => void;
}) {
  const [q, setQ] = useState("");
  const [eol, setEol] = useState(false);
  const selected = list?.find((o) => o.id === value);
  const matches = useMemo(() => {
    if (!list) return [];
    const words = q.toLowerCase().split(/\s+/).filter(Boolean);
    return list
      .filter((o) => eol || !o.eol || o.id === value)
      .filter((o) => {
        const hay = `${o.name} ${o.id} ${o.aliases.join(" ")} ${o.vendor}`.toLowerCase();
        return words.every((w) => hay.includes(w));
      })
      .slice(0, 200);
  }, [list, q, eol, value]);

  if (!list) return <Spinner />;
  return (
    <div className="space-y-2">
      <div className="flex items-center gap-3">
        <Input
          value={q}
          placeholder={selected ? selected.name : "Type to search, e.g. ubuntu 24, windows 11, debian"}
          onChange={(e) => setQ(e.target.value)}
          className="max-w-md"
        />
        <label className="flex items-center gap-2 text-[13px] text-muted-foreground whitespace-nowrap">
          <input type="checkbox" checked={eol} onChange={(e) => setEol(e.target.checked)} />
          Include end-of-life operating systems
        </label>
      </div>
      <div className="max-h-56 overflow-auto rounded-md border divide-y">
        {matches.length === 0 && <p className="px-3 py-2 text-sm text-muted-foreground">No match.</p>}
        {matches.map((o) => (
          <button
            key={o.id}
            type="button"
            onClick={() => onChange(o)}
            className={cn(
              "w-full text-left px-3 py-1.5 text-sm flex items-center justify-between gap-3 hover:bg-muted/60",
              o.id === value && "bg-primary/10 font-medium",
            )}
          >
            <span>
              {o.name}
              {o.eol && <span className="ml-2 text-[12px] text-muted-foreground">(end of life)</span>}
            </span>
            <span className="text-[12px] text-muted-foreground font-mono">{o.id}</span>
          </button>
        ))}
      </div>
    </div>
  );
}

function PoolVolumePicker({
  host,
  res,
  pool,
  volume,
  onChange,
  filter,
}: {
  host: string;
  res: HostResources;
  pool: string;
  volume: string;
  onChange: (v: { pool: string; volume: string }) => void;
  filter?: (v: PoolVolume) => boolean;
}) {
  const activePools = res.pools.filter((p) => p.active);
  const [vols, setVols] = useState<PoolVolume[] | null>(null);
  const [err, setErr] = useState("");

  useEffect(() => {
    if (!pool) return;
    setVols(null);
    setErr("");
    api
      .poolVolumes(host, pool)
      .then((r) => setVols(filter ? r.volumes.filter(filter) : r.volumes))
      .catch((e) => setErr(e instanceof Error ? e.message : String(e)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [host, pool]);

  if (!activePools.length)
    return <p className="text-sm text-muted-foreground">This host has no active storage pools.</p>;
  return (
    <div className="grid grid-cols-2 gap-3">
      <Field label="Storage pool">
        <NativeSelect value={pool} onChange={(e) => onChange({ pool: e.target.value, volume: "" })}>
          <option value="">Choose…</option>
          {activePools.map((p) => (
            <option key={p.name} value={p.name}>
              {p.name} ({p.type})
            </option>
          ))}
        </NativeSelect>
      </Field>
      <Field label="Volume" hint={err || (vols && !vols.length ? "No matching volumes in this pool." : "")}>
        <NativeSelect value={volume} disabled={!pool || !vols} onChange={(e) => onChange({ pool, volume: e.target.value })}>
          <option value="">{!pool ? "Choose a pool first" : vols ? "Choose…" : "Loading…"}</option>
          {(vols || []).map((v) => (
            <option key={v.name} value={v.name}>
              {v.name} ({formatBytes(v.capacity_bytes)})
            </option>
          ))}
        </NativeSelect>
      </Field>
    </div>
  );
}

// ---- the wizard -----------------------------------------------------------------

function defaultSpec(): NewVmSpec {
  return {
    name: "",
    os: "",
    vcpus: 2,
    memory_mib: 4096,
    firmware: "bios",
    cpu: { mode: "host-passthrough", model: "", topology: null },
    install: { type: "iso", iso_pool: "", iso_volume: "" },
    disk: { mode: "new", pool: "", size_gib: 20, format: "qcow2", bus: "virtio", volume: "" },
    network: { type: "network", source: "", model: "virtio" },
    start: true,
  };
}

export function CreateVmWizard({
  host,
  open,
  onOpenChange,
  onCreated,
}: {
  host: string;
  open: boolean;
  onOpenChange: (v: boolean) => void;
  onCreated?: () => void;
}) {
  const [step, setStep] = useState(0);
  const [spec, setSpec] = useState<NewVmSpec>(defaultSpec);
  const [res, setRes] = useState<HostResources | null>(null);
  const [osList, setOsList] = useState<OsEntry[] | null>(null);
  const [resErr, setResErr] = useState("");
  const [preview, setPreview] = useState<{ xml: string; volume: string | null } | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  // Load what the host offers whenever the wizard opens.
  useEffect(() => {
    if (!open) return;
    setStep(0);
    setError("");
    setPreview(null);
    setRes(null);
    setResErr("");
    if (!osList)
      api
        .osinfo()
        .then((r) => setOsList(r.os))
        .catch(() => setOsList([]));
    api
      .resources(host)
      .then((r) => {
        setRes(r);
        // Nothing is pre-selected from the host's pools/networks; options the
        // host can't offer (no pools / no networks) are not left selected.
        const s = defaultSpec();
        const hasPools = r.pools.some((p) => p.active);
        if (!hasPools) {
          s.install.type = "none";
          s.disk.mode = "none";
        }
        if (!r.networks.length) s.network.type = "none";
        if (!r.cpu.modes.includes("host-passthrough")) s.cpu.mode = (r.cpu.modes[0] || "host-passthrough") as NewVmSpec["cpu"]["mode"];
        setSpec(s);
      })
      .catch((e) => setResErr(e instanceof Error ? e.message : String(e)));
  }, [open, host]);

  const set = (patch: Partial<NewVmSpec>) => setSpec((s) => ({ ...s, ...patch }));
  const setInstall = (p: Partial<NewVmSpec["install"]>) => setSpec((s) => ({ ...s, install: { ...s.install, ...p } }));
  const setDisk = (p: Partial<NewVmSpec["disk"]>) => setSpec((s) => ({ ...s, disk: { ...s.disk, ...p } }));
  const setNet = (p: Partial<NewVmSpec["network"]>) => setSpec((s) => ({ ...s, network: { ...s.network, ...p } }));
  const setCpu = (p: Partial<NewVmSpec["cpu"]>) => setSpec((s) => ({ ...s, cpu: { ...s.cpu, ...p } }));
  const setTopo = (p: Partial<NonNullable<NewVmSpec["cpu"]["topology"]>>) =>
    setSpec((s) => {
      const t = { ...(s.cpu.topology || { sockets: 1, cores: s.vcpus, threads: 1 }), ...p };
      return { ...s, cpu: { ...s.cpu, topology: t }, vcpus: t.sockets * t.cores * t.threads };
    });

  // Simple per-step checks (the server checks everything again).
  function stepProblem(i: number): string {
    if (i === 0) {
      if (!NAME_RE.test(spec.name)) return "Enter a name: letters, digits, '.', '_' or '-'.";
      if (!spec.os) return "Choose the operating system.";
      if (spec.install.type === "iso" && !(spec.install.iso_pool && spec.install.iso_volume))
        return "Choose the installation ISO from a storage pool.";
    }
    if (i === 1 && res) {
      const t = spec.cpu.topology;
      if (t && Math.min(t.sockets, t.cores, t.threads) < 1) return "Sockets, cores and threads must each be at least 1.";
      if (spec.vcpus < 1 || spec.vcpus > res.host_cpus) return `vCPUs must be 1–${res.host_cpus}.`;
      if (spec.cpu.mode === "custom" && !spec.cpu.model) return "Choose a CPU model.";
      if (spec.memory_mib < 128 || spec.memory_mib > res.host_memory_mib) return "Memory is out of range.";
    }
    if (i === 2) {
      if (spec.install.type === "import" && spec.disk.mode !== "existing")
        return "Importing needs an existing disk.";
      if (spec.disk.mode === "new" && (!spec.disk.pool || !spec.disk.size_gib)) return "Choose a pool and a size.";
      if (spec.disk.mode === "existing" && !(spec.disk.pool && spec.disk.volume))
        return "Choose the existing disk from a storage pool.";
    }
    if (i === 3) {
      if (spec.network.type !== "none" && !spec.network.source) return "Choose a network.";
      if (spec.install.type === "pxe" && spec.network.type === "none") return "Network boot needs a network.";
    }
    return "";
  }

  async function next() {
    const p = stepProblem(step);
    if (p) {
      setError(p);
      return;
    }
    setError("");
    if (step === 3) {
      setBusy(true);
      try {
        setPreview(await api.previewVm(host, spec));
        setStep(4);
      } catch (e) {
        setError(e instanceof ApiError ? e.message : String(e));
      } finally {
        setBusy(false);
      }
      return;
    }
    // Import uses the existing disk: jump to storage with "existing" preselected.
    if (step === 0 && spec.install.type === "import") setDisk({ mode: "existing" });
    setStep(step + 1);
  }

  async function create() {
    setBusy(true);
    setError("");
    try {
      const r = await api.createVm(host, spec);
      toast({
        title: `VM '${r.name}' created on ${host}`,
        description: r.warning || (r.started ? "It is starting now." : "It was not started."),
        variant: r.warning ? "error" : "default",
      });
      onCreated?.();
      onOpenChange(false);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  const memGiB = spec.memory_mib / 1024;
  const profile = osList?.find((p) => p.id === spec.os);
  const hw = profile?.hw;
  const BUS_LABEL: Record<string, string> = { virtio: "VirtIO", scsi: "SCSI (virtio-scsi)", sata: "SATA", ide: "IDE" };
  const selectedPool = res?.pools.find((p) => p.name === spec.disk.pool);
  const rawOnly = !!selectedPool && !["dir", "fs", "netfs"].includes(selectedPool.type);

  let body: ReactNode = null;
  if (resErr) body = <p className="text-sm text-destructive">Could not read this host's resources: {resErr}</p>;
  else if (!res)
    body = (
      <div className="h-full flex items-center justify-center">
        <Spinner className="h-6 w-6 text-muted-foreground" />
      </div>
    );
  else if (step === 0)
    body = (
      <div className="space-y-5">
        <Field label="Name">
          <Input value={spec.name} autoFocus placeholder="my-vm" onChange={(e) => set({ name: e.target.value.trim() })} />
        </Field>
        <Field
          label="Operating system"
          hint={
            profile && hw
              ? `${profile.name} · machine ${hw.machine === "pc" ? "i440FX" : "Q35"} · disk ${hw.disk_bus} · network ${hw.nic}${hw.windows ? " · local-time clock, Hyper-V" : ""} (from libosinfo)`
              : "Required, as in virt-manager: it sets the machine type and hardware defaults."
          }
        >
          <OsPicker
            list={osList}
            value={spec.os}
            onChange={(o) =>
              setSpec((s) => ({
                ...s,
                os: o.id,
                disk: { ...s.disk, bus: o.hw.disk_bus },
                network: { ...s.network, model: o.hw.nic },
              }))
            }
          />
        </Field>
        <div className="space-y-2">
          <span className="text-sm font-medium">How will the operating system be installed?</span>
          <div className="grid sm:grid-cols-2 gap-2">
            <Choice
              checked={spec.install.type === "iso"}
              onSelect={() => setInstall({ type: "iso" })}
              disabled={!res.pools.some((p) => p.active)}
              title="Local install media (ISO)"
              desc={res.pools.some((p) => p.active) ? "Boot an installer ISO from a storage pool." : "No active storage pools on this host."}
            />
            <Choice
              checked={spec.install.type === "import"}
              onSelect={() => setInstall({ type: "import" })}
              disabled={!res.pools.some((p) => p.active)}
              title="Import existing disk image"
              desc={res.pools.some((p) => p.active) ? "The disk already has an installed system." : "No active storage pools on this host."}
            />
            <Choice
              checked={spec.install.type === "pxe"}
              onSelect={() => setInstall({ type: "pxe" })}
              title="Network boot (PXE)"
              desc="Boot from the network first."
            />
            <Choice
              checked={spec.install.type === "none"}
              onSelect={() => setInstall({ type: "none" })}
              title="No install media"
              desc="Create the VM only; add media later."
            />
          </div>
        </div>
        {spec.install.type === "iso" && (
          <PoolVolumePicker
            host={host}
            res={res}
            pool={spec.install.iso_pool || ""}
            volume={spec.install.iso_volume || ""}
            filter={(v) => v.name.toLowerCase().endsWith(".iso")}
            onChange={(v) => setInstall({ iso_pool: v.pool, iso_volume: v.volume })}
          />
        )}
      </div>
    );
  else if (step === 1)
    body = (
      <div className="space-y-5">
        <div className="grid grid-cols-2 gap-4">
          <Field
            label="vCPUs"
            hint={spec.cpu.topology ? "Set by the topology below." : `Host has ${res.host_cpus} CPUs.`}
          >
            <Input
              type="number"
              min={1}
              max={res.host_cpus}
              value={spec.vcpus}
              disabled={!!spec.cpu.topology}
              onChange={(e) => set({ vcpus: Number(e.target.value) })}
            />
          </Field>
          <Field label="Memory (GiB)" hint={`Host has ${(res.host_memory_mib / 1024).toFixed(0)} GiB.`}>
            <Input
              type="number"
              min={0.5}
              step={0.5}
              value={memGiB}
              onChange={(e) => set({ memory_mib: Math.round(Number(e.target.value) * 1024) })}
            />
          </Field>
        </div>

        <div className="rounded-lg border p-4 space-y-3">
          <label className="flex items-center gap-2 text-sm font-medium">
            <input
              type="checkbox"
              checked={!!spec.cpu.topology}
              onChange={(e) =>
                e.target.checked
                  ? setTopo({ sockets: 1, cores: spec.vcpus || 1, threads: 1 })
                  : setCpu({ topology: null })
              }
            />
            Manually set CPU topology
          </label>
          {spec.cpu.topology && (
            <div className="grid grid-cols-3 gap-4">
              {(["sockets", "cores", "threads"] as const).map((k) => (
                <Field key={k} label={k.charAt(0).toUpperCase() + k.slice(1)}>
                  <Input
                    type="number"
                    min={1}
                    value={spec.cpu.topology![k]}
                    onChange={(e) => setTopo({ [k]: Math.max(0, Number(e.target.value)) })}
                  />
                </Field>
              ))}
            </div>
          )}
          {spec.cpu.topology && (
            <p className="text-[12px] text-muted-foreground">
              {spec.cpu.topology.sockets} × {spec.cpu.topology.cores} × {spec.cpu.topology.threads} ={" "}
              <span className="font-medium text-foreground">{spec.vcpus} vCPUs</span>
            </p>
          )}
        </div>

        <Field
          label="CPU model"
          hint="Only the modes and models this host supports (virsh domcapabilities)."
        >
          <NativeSelect
            value={spec.cpu.mode === "custom" ? `custom:${spec.cpu.model || ""}` : spec.cpu.mode}
            onChange={(e) => {
              const v = e.target.value;
              if (v.startsWith("custom:")) setCpu({ mode: "custom", model: v.slice(7) });
              else setCpu({ mode: v as NewVmSpec["cpu"]["mode"], model: "" });
            }}
            className="max-w-md"
          >
            {res.cpu.modes.includes("host-passthrough") && (
              <option value="host-passthrough">host-passthrough (copy the host CPU)</option>
            )}
            {res.cpu.modes.includes("host-model") && (
              <option value="host-model">
                host-model{res.cpu.host_model ? ` (${res.cpu.host_model})` : ""}
              </option>
            )}
            {res.cpu.modes.includes("custom") && res.cpu.models.length > 0 && (
              <optgroup label="Named models">
                {spec.cpu.mode === "custom" && !spec.cpu.model && <option value="custom:">Choose…</option>}
                {res.cpu.models.map((m) => (
                  <option key={m} value={`custom:${m}`}>
                    {m}
                  </option>
                ))}
              </optgroup>
            )}
          </NativeSelect>
        </Field>

        <div className="space-y-2">
          <span className="text-sm font-medium">Firmware</span>
          <div className="grid sm:grid-cols-2 gap-2">
            <Choice
              checked={spec.firmware === "bios"}
              onSelect={() => set({ firmware: "bios" })}
              title="BIOS"
              desc="Legacy boot (SeaBIOS)."
            />
            <Choice
              checked={spec.firmware === "uefi"}
              onSelect={() => set({ firmware: "uefi" })}
              disabled={!res.uefi_available}
              title="UEFI"
              desc={res.uefi_available ? "OVMF, Secure Boot off." : "Not available: OVMF is not installed on this host."}
            />
          </div>
        </div>
        <p className="text-[12px] text-muted-foreground">
          Machine type: {hw?.machine === "pc" ? "i440FX" : "Q35"} (from the operating system).
        </p>
      </div>
    );
  else if (step === 2)
    body = (
      <div className="space-y-5">
        <div className="grid sm:grid-cols-3 gap-2">
          <Choice
            checked={spec.disk.mode === "new"}
            onSelect={() => setDisk({ mode: "new", pool: "", volume: "" })}
            disabled={spec.install.type === "import" || !res.pools.some((p) => p.active)}
            title="Create a new disk"
            desc={res.pools.some((p) => p.active) ? "In a storage pool." : "No active storage pools on this host."}
          />
          <Choice
            checked={spec.disk.mode === "existing"}
            onSelect={() => setDisk({ mode: "existing", pool: "", volume: "" })}
            disabled={!res.pools.some((p) => p.active)}
            title="Use an existing disk"
            desc="A volume in a storage pool."
          />
          <Choice
            checked={spec.disk.mode === "none"}
            onSelect={() => setDisk({ mode: "none" })}
            disabled={spec.install.type === "import"}
            title="No disk"
            desc="E.g. a live ISO."
          />
        </div>

        {!res.pools.some((p) => p.active) && (
          <p className="text-[12px] text-muted-foreground">
            This host has no active storage pools, so only "No disk" is possible. To add disks, define and
            start a pool on the host (for example <span className="font-mono">virsh pool-define-as images dir
            --target /var/lib/libvirt/images</span>, then pool-build and pool-start).
          </p>
        )}

        {spec.disk.mode === "new" && (
          <div className="grid grid-cols-3 gap-4">
            <Field
              label="Pool"
              hint={selectedPool ? `${formatBytes(selectedPool.available_bytes)} free` : undefined}
            >
              <NativeSelect value={spec.disk.pool} onChange={(e) => setDisk({ pool: e.target.value })}>
                <option value="">Choose…</option>
                {res.pools
                  .filter((p) => p.active)
                  .map((p) => (
                    <option key={p.name} value={p.name}>
                      {p.name} ({p.type})
                    </option>
                  ))}
              </NativeSelect>
            </Field>
            <Field label="Size (GiB)">
              <Input
                type="number"
                min={1}
                value={spec.disk.size_gib}
                onChange={(e) => setDisk({ size_gib: Number(e.target.value) })}
              />
            </Field>
            <Field label="Format" hint={rawOnly ? "This pool type only holds raw volumes." : "qcow2 grows as it is used."}>
              <NativeSelect
                value={rawOnly ? "raw" : spec.disk.format}
                disabled={rawOnly}
                onChange={(e) => setDisk({ format: e.target.value as "qcow2" | "raw" })}
              >
                <option value="qcow2">qcow2</option>
                <option value="raw">raw</option>
              </NativeSelect>
            </Field>
          </div>
        )}

        {spec.disk.mode === "existing" && (
          <PoolVolumePicker
            host={host}
            res={res}
            pool={spec.disk.pool || ""}
            volume={spec.disk.volume || ""}
            onChange={(v) => setDisk({ pool: v.pool, volume: v.volume })}
          />
        )}

        {spec.disk.mode !== "none" && (
          <Field
            label="Disk bus"
            hint={
              hw?.windows
                ? "Windows installers need the VirtIO drivers for VirtIO/SCSI; SATA/IDE work out of the box."
                : hw?.machine === "pc"
                  ? "Machine type i440FX (IDE available)."
                  : "Machine type Q35 (has no IDE)."
            }
          >
            <NativeSelect
              value={spec.disk.bus}
              onChange={(e) => setDisk({ bus: e.target.value as NewVmSpec["disk"]["bus"] })}
              className="max-w-xs"
            >
              {(hw?.disk_buses || ["virtio"]).map((b) => (
                <option key={b} value={b}>
                  {BUS_LABEL[b]}
                </option>
              ))}
            </NativeSelect>
          </Field>
        )}
      </div>
    );
  else if (step === 3)
    body = (
      <div className="space-y-5">
        <div className="grid sm:grid-cols-2 gap-2">
          <Choice
            checked={spec.network.type === "network"}
            onSelect={() => setNet({ type: "network", source: "" })}
            disabled={!res.networks.length}
            title="Virtual network"
            desc={res.networks.length ? "One of this host's libvirt networks (virsh net-list)." : "This host has no libvirt networks."}
          />
          <Choice
            checked={spec.network.type === "none"}
            onSelect={() => setNet({ type: "none", source: "" })}
            title="No network"
          />
        </div>
        {spec.network.type === "network" && (
          <Field label="Network">
            <NativeSelect
              value={spec.network.source}
              onChange={(e) => setNet({ source: e.target.value })}
              className="max-w-xs"
            >
              <option value="">Choose…</option>
              {res.networks.map((n) => (
                <option key={n.name} value={n.name}>
                  {n.name}
                  {n.bridge ? ` (${n.bridge})` : ""}
                  {n.active ? "" : " — inactive"}
                </option>
              ))}
            </NativeSelect>
          </Field>
        )}
        {spec.network.type !== "none" && (
          <Field label="Device model">
            <NativeSelect
              value={spec.network.model}
              onChange={(e) => setNet({ model: e.target.value as NewVmSpec["network"]["model"] })}
              className="max-w-xs"
            >
              <option value="virtio">virtio</option>
              <option value="e1000e">e1000e</option>
              <option value="e1000">e1000</option>
              <option value="rtl8139">rtl8139</option>
            </NativeSelect>
          </Field>
        )}
      </div>
    );
  else if (step === 4 && preview) {
    const installText = {
      iso: `ISO: ${spec.install.iso_pool}/${spec.install.iso_volume}`,
      import: "Import existing disk",
      pxe: "Network boot (PXE)",
      none: "No install media",
    }[spec.install.type];
    const diskText =
      spec.disk.mode === "new"
        ? `New ${spec.disk.size_gib} GiB ${rawOnly ? "raw" : spec.disk.format} in ${spec.disk.pool} (${preview.volume})`
        : spec.disk.mode === "existing"
          ? `${spec.disk.pool}/${spec.disk.volume}`
          : "None";
    body = (
      <div className="space-y-5">
        <dl className="grid grid-cols-[140px_1fr] gap-x-6 gap-y-2 text-sm">
          {[
            ["Name", spec.name],
            ["Host", host],
            ["Operating system", `${profile?.name || spec.os} · machine ${hw?.machine === "pc" ? "i440FX" : "Q35"}`],
            ["Install", installText],
            ["CPU / memory", `${spec.vcpus} vCPU, ${memGiB} GiB`],
            [
              "CPU model",
              (spec.cpu.mode === "custom" ? spec.cpu.model : spec.cpu.mode) +
                (spec.cpu.topology
                  ? ` · ${spec.cpu.topology.sockets} socket(s) × ${spec.cpu.topology.cores} core(s) × ${spec.cpu.topology.threads} thread(s)`
                  : ""),
            ],
            ["Firmware", spec.firmware === "uefi" ? "UEFI" : "BIOS"],
            ["Disk", spec.disk.mode === "none" ? "None" : `${diskText} · ${spec.disk.bus}`],
            ["Network", spec.network.type === "none" ? "None" : `${spec.network.type} ${spec.network.source} · ${spec.network.model}`],
          ].map(([k, v]) => (
            <div key={k} className="contents">
              <dt className="text-muted-foreground">{k}</dt>
              <dd className="font-medium break-all">{v}</dd>
            </div>
          ))}
        </dl>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={spec.start} onChange={(e) => set({ start: e.target.checked })} />
          Start the VM after creating it
        </label>
        <details className="rounded-lg border">
          <summary className="cursor-pointer px-4 py-2 text-sm font-medium">Domain XML that will be defined</summary>
          <pre className="px-4 py-3 text-[12px] leading-relaxed overflow-auto max-h-72 border-t bg-muted/30">{preview.xml}</pre>
        </details>
        <p className="text-[12px] text-muted-foreground">
          After it is created you can change anything with the XML editor (virsh edit).
        </p>
      </div>
    );
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-4xl w-[96vw] h-[85vh] p-0 overflow-hidden gap-0 flex flex-col">
        <DialogHeader className="px-5 py-3 border-b shrink-0">
          <DialogTitle className="flex items-center gap-2 text-base">
            <Sparkles className="h-5 w-5 text-emerald-600" />
            New virtual machine
            <span className="text-muted-foreground font-normal text-sm">· {host}</span>
          </DialogTitle>
          <DialogDescription className="sr-only">Create a new virtual machine step by step</DialogDescription>
        </DialogHeader>

        <div className="flex-1 min-h-0 grid grid-cols-[210px_1fr]">
          <ol className="border-r bg-muted/30 py-3">
            {STEPS.map((s, i) => (
              <li
                key={s.title}
                className={cn(
                  "px-4 py-2 flex items-center gap-2.5 text-sm",
                  i === step ? "font-medium text-foreground" : "text-muted-foreground"
                )}
              >
                <span
                  className={cn(
                    "h-6 w-6 rounded-full flex items-center justify-center text-[12px] border",
                    i < step && "bg-emerald-600 border-emerald-600 text-white",
                    i === step && "border-emerald-600 text-emerald-600"
                  )}
                >
                  {i < step ? <Check className="h-3.5 w-3.5" /> : i + 1}
                </span>
                {s.title}
              </li>
            ))}
          </ol>

          <div className="flex flex-col min-h-0">
            <div className="flex-1 overflow-y-auto p-6">
              <h2 className="text-lg font-semibold mb-4 flex items-center gap-2">
                {STEPS[step].icon}
                {STEPS[step].title}
              </h2>
              {body}
            </div>
            {error && (
              <div className="mx-6 mb-3 rounded-md border border-destructive/40 bg-destructive/5 px-3 py-2 text-sm text-destructive whitespace-pre-line">
                {error}
              </div>
            )}
            <div className="border-t px-6 py-3 flex items-center gap-2">
              <Server className="h-4 w-4 text-muted-foreground" />
              <span className="text-[12px] text-muted-foreground">Step {step + 1} of {STEPS.length}</span>
              <div className="ml-auto flex gap-2">
                <Button variant="outline" size="sm" disabled={step === 0 || busy} onClick={() => { setError(""); setStep(step - 1); }}>
                  <ChevronLeft className="h-4 w-4 mr-1" /> Back
                </Button>
                {step < 4 ? (
                  <Button size="sm" disabled={!res || busy} onClick={next}>
                    {busy ? <Spinner className="h-4 w-4 mr-1" /> : null}
                    Next <ChevronRight className="h-4 w-4 ml-1" />
                  </Button>
                ) : (
                  <Button size="sm" disabled={busy} onClick={create} className="bg-emerald-600 hover:bg-emerald-700 text-white">
                    {busy ? <Spinner className="h-4 w-4 mr-1" /> : <Plus className="h-4 w-4 mr-1" />}
                    Create VM
                  </Button>
                )}
              </div>
            </div>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
