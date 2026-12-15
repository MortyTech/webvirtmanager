import { useMemo, useState } from "react";
import { Plus,
  Activity,
  ChevronUp,
  Download,
  FileCode,
  FileUp,
  MonitorPlay,
  Play,
  Power,
  RefreshCw,
  RotateCcw,
  Search,
  Square,
} from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Spinner } from "@/components/ui/misc";
import { Input } from "@/components/ui/input";
import type { HostStatus, VmRow } from "@/types";
import { cn, formatKiB } from "@/lib/utils";

const STATE_STYLES: Record<string, string> = {
  running: "border-emerald-500/40 bg-emerald-500/10 text-emerald-600",
  blocked: "border-zinc-400/40 bg-zinc-400/10 text-zinc-500",
  paused: "border-amber-500/40 bg-amber-500/10 text-amber-600",
  shutdown: "border-zinc-400/40 bg-zinc-400/10 text-zinc-500",
  stopped: "border-zinc-400/40 bg-zinc-400/10 text-zinc-500",
  crashed: "border-red-500/40 bg-red-500/10 text-red-600",
  suspended: "border-amber-500/40 bg-amber-500/10 text-amber-600",
};

// Power-state sort priority (running first, dead last).
const STATE_ORDER: Record<string, number> = {
  running: 0,
  paused: 1,
  suspended: 2,
  blocked: 3,
  shutdown: 4,
  stopped: 5,
  crashed: 6,
};

// Selected / primary buttons are tinted outlines, not solid fills: a solid fill
// next to outlined buttons looks bigger although the size is the same.
const TINTED =
  "border-emerald-600/60 bg-emerald-600/10 text-emerald-700 hover:bg-emerald-600/20 hover:text-emerald-700 dark:text-emerald-400 dark:hover:text-emerald-400";

type SortKey = "name" | "host" | "state" | "vcpu" | "memory";

function compare(a: VmRow, b: VmRow, key: SortKey): number {
  switch (key) {
    case "name":
      return a.name.localeCompare(b.name);
    case "host":
      return a.host.localeCompare(b.host);
    case "state":
      return (STATE_ORDER[a.state] ?? 99) - (STATE_ORDER[b.state] ?? 99);
    case "vcpu":
      return a.vcpu - b.vcpu;
    case "memory":
      return a.max_memory_kib - b.max_memory_kib;
  }
}

/** Remembered in the browser: sort order and the host filter of "All VMs". */
function useStored<T>(key: string, initial: T) {
  const [value, setValue] = useState<T>(() => {
    try {
      const v = localStorage.getItem(key);
      return v ? (JSON.parse(v) as T) : initial;
    } catch {
      return initial;
    }
  });
  const set = (v: T) => {
    setValue(v);
    localStorage.setItem(key, JSON.stringify(v));
  };
  return [value, set] as const;
}

export function VmTable({
  host,
  allHosts,
  vms,
  loading,
  onAction,
  onStats,
  onDetails,
  onConsole,
  onEditXml,
  onExportXml,
  onImportXml,
  onCreateVm,
  busyKey,
}: {
  host: HostStatus | null;
  /** Set in the "All VMs" view: every host; adds the Host column and filter. */
  allHosts: HostStatus[] | null;
  vms: VmRow[];
  loading: boolean;
  onAction: (vm: VmRow, action: string) => void;
  onStats: (vm: VmRow) => void;
  onDetails: (vm: VmRow) => void;
  onConsole: (vm: VmRow) => void;
  onEditXml: (vm: VmRow) => void;
  onExportXml: (vm: VmRow) => void;
  onImportXml: () => void;
  onCreateVm: () => void;
  busyKey: string | null;
}) {
  const all = !!allHosts;
  const reachable = all || !!host?.reachable;
  const [sort, setSort] = useStored<{ key: SortKey; dir: "asc" | "desc" }>("webvirt.vms.sort", {
    key: "name",
    dir: "asc",
  });
  const [picked, setPicked] = useStored<string[]>("webvirt.vms.hosts", []);
  const [query, setQuery] = useState("");
  // Only the all-hosts view can sort by host.
  const sortKey: SortKey = !all && sort.key === "host" ? "name" : sort.key;
  const sortDir = sort.dir;
  // Forget hosts that no longer exist; nothing picked = show every host.
  const filter = picked.filter((n) => allHosts?.some((h) => h.host === n));

  function toggleSort(key: SortKey) {
    setSort({ key, dir: sortKey === key && sortDir === "asc" ? "desc" : "asc" });
  }

  function toggleHost(name: string) {
    const next = filter.includes(name) ? filter.filter((n) => n !== name) : [...filter, name];
    setPicked(next.length === allHosts?.length ? [] : next);
  }

  const shown = useMemo(() => {
    const dir = sortDir === "asc" ? 1 : -1;
    const q = all ? query.trim().toLowerCase() : "";
    return vms
      .filter((v) => !all || !filter.length || filter.includes(v.host))
      .filter((v) => !q || v.name.toLowerCase().includes(q))
      .sort((a, b) => compare(a, b, sortKey) * dir || a.name.localeCompare(b.name) || a.host.localeCompare(b.host));
  }, [vms, all, query, filter.join("\n"), sortKey, sortDir]); // eslint-disable-line react-hooks/exhaustive-deps

  const unreachable = allHosts?.filter((h) => !h.reachable).map((h) => h.host) ?? [];

  const SortIcon = ({ active }: { active: boolean }) =>
    active ? (
      <ChevronUp
        className={cn("h-3 w-3 transition-transform", sortDir === "desc" && "rotate-180")}
      />
    ) : (
      <ChevronUp className="h-3 w-3 opacity-25" />
    );

  const th = (key: SortKey, label: string, className: string, right = false) => (
    <th className={cn("font-medium py-2 align-middle", right ? "text-right" : "text-left", className)}>
      <button
        onClick={() => toggleSort(key)}
        className={cn(
          "flex items-center gap-1 uppercase hover:text-foreground transition-colors",
          right && "ml-auto",
        )}
      >
        {label} <SortIcon active={sortKey === key} />
      </button>
    </th>
  );

  return (
    <Card className="h-fit">
      <CardHeader className="pb-3 flex flex-row items-center justify-between space-y-0">
        {all ? (
          <div>
            <CardTitle className="text-sm">All VMs</CardTitle>
            <p className="text-xs text-muted-foreground mt-1">
              {shown.length === vms.length ? `${vms.length} VMs` : `${shown.length} of ${vms.length} VMs`} ·{" "}
              {allHosts!.length - unreachable.length} of {allHosts!.length} hosts reachable
              {unreachable.length > 0 && ` (not listed: ${unreachable.join(", ")})`}
            </p>
          </div>
        ) : (
        <div>
          <CardTitle className="text-sm flex items-center gap-2">
            <span>{host?.host ?? "—"}</span>
            <Badge
              className={cn(
                "text-[12px]",
                reachable
                  ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-600"
                  : "border-zinc-400/40 bg-zinc-400/10 text-zinc-500"
              )}
            >
              {reachable ? "reachable" : "unreachable"}
            </Badge>
          </CardTitle>
          <p className="text-xs text-muted-foreground mt-1">
            {reachable ? host?.hostname : host?.error || "Could not connect to libvirt on this host"}
          </p>
        </div>
        )}
        <div className="flex items-center gap-2">
          {!all && reachable && (
            <>
              <Button size="sm" variant="outline" onClick={onCreateVm} className={cn("h-7 w-32", TINTED)} title="Create a new VM step by step">
                <Plus className="h-3.5 w-3.5 mr-1" /> New VM
              </Button>
              <Button size="sm" variant="outline" onClick={onImportXml} className="h-7 w-32" title="Define a new VM from XML (virsh define)">
                <FileUp className="h-3.5 w-3.5 mr-1" /> Import XML
              </Button>
            </>
          )}
          {loading && <Spinner className="text-muted-foreground" />}
        </div>
      </CardHeader>
      <CardContent className="p-0">
        {all && (
          <div className="flex flex-wrap items-center gap-2 px-4 pb-3 border-b border-border">
            <div className="relative">
              <Search className="absolute left-2 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-muted-foreground" />
              <Input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search by name"
                className="h-7 w-48 pl-7 text-xs"
              />
            </div>
            <span className="text-[13px] text-muted-foreground ml-1">Hosts:</span>
            <Button size="xs" variant="outline" className={cn(!filter.length && TINTED)} onClick={() => setPicked([])}>
              All
            </Button>
            {allHosts!.map((h) => (
              <Button
                key={h.host}
                size="xs"
                variant="outline"
                className={cn(filter.includes(h.host) && TINTED)}
                aria-pressed={filter.includes(h.host)}
                onClick={() => toggleHost(h.host)}
              >
                <span className={cn("h-1.5 w-1.5 rounded-full", h.reachable ? "bg-emerald-500" : "bg-zinc-400")} />
                {h.host}
                <span className="opacity-60 tabular-nums">{vms.filter((v) => v.host === h.host).length}</span>
              </Button>
            ))}
          </div>
        )}
        {!reachable || shown.length === 0 ? (
          <div className="px-6 py-10 text-center text-sm text-muted-foreground">
            {all
              ? loading && !vms.length
                ? "Loading…"
                : vms.length
                  ? "No VM matches the filter."
                  : "No VMs on the reachable hosts."
              : reachable
                ? "No domains defined on this host."
                : "Connect libvirt (qemu+ssh) to list domains."}
          </div>
        ) : (
          // A real <table> guarantees consistent column widths across ALL rows
          // (header + data) — table-layout:auto sizes each column to its
          // widest cell, so STATE sits right beside the longest name AND every
          // row's columns line up vertically.
          <div className="overflow-x-auto">
            <table className="w-full text-sm border-collapse">
              <thead>
                <tr className="border-b border-border text-[13px] font-medium text-muted-foreground uppercase tracking-wide">
                  {th("name", "Name", "px-4")}
                  {all && th("host", "Host", "px-2")}
                  {th("state", "State", "px-2")}
                  {th("vcpu", "vCPU", "px-2", true)}
                  {th("memory", "Memory", "px-2", true)}
                  <th className="text-right font-medium px-4 py-2 align-middle">Actions</th>
                </tr>
              </thead>
              <tbody>
                {shown.map((vm) => {
                  const isRunning = vm.state === "running";
                  const isBusy = busyKey === `${vm.host}:${vm.name}`;
                  return (
                    <tr key={`${vm.host}:${vm.uuid || vm.name}`} className="border-b border-border last:border-0">
                      <td className="px-4 py-2.5 align-middle">
                        <button
                          type="button"
                          onClick={() => onDetails(vm)}
                          title="Show details"
                          className="font-medium truncate max-w-[260px] text-left hover:text-emerald-600 hover:underline underline-offset-2"
                        >
                          {vm.name}
                        </button>
                      </td>
                      {all && <td className="px-2 py-2.5 align-middle text-muted-foreground">{vm.host}</td>}
                      <td className="px-2 py-2.5 align-middle">
                        <Badge
                          variant="outline"
                          className={cn(
                            "w-20 justify-center whitespace-nowrap gap-1.5",
                            STATE_STYLES[vm.state]
                          )}
                        >
                          <span
                            className={cn(
                              "h-1.5 w-1.5 rounded-full",
                              vm.state === "running" && "bg-emerald-500",
                              vm.state === "paused" && "bg-amber-500",
                              (vm.state === "stopped" || vm.state === "shutdown") && "bg-zinc-400"
                            )}
                          />
                          {vm.state}
                        </Badge>
                      </td>
                      <td className="px-2 py-2.5 align-middle text-right tabular-nums">{vm.vcpu}</td>
                      <td className="px-2 py-2.5 align-middle text-right tabular-nums">
                        {formatKiB(vm.max_memory_kib)}
                      </td>
                      <td className="px-4 py-2.5 align-middle">
                        <div className="flex items-center justify-end gap-1">
                          {isRunning ? (
                            <>
                              <Button size="xs" variant="ghost" onClick={() => onAction(vm, "soft-shutdown")} title="Soft shutdown (ACPI)">
                                <Power className="h-3.5 w-3.5" />
                              </Button>
                              <Button size="xs" variant="ghost" onClick={() => onAction(vm, "soft-reboot")} title="Soft reboot (ACPI)">
                                <RefreshCw className="h-3.5 w-3.5" />
                              </Button>
                              <Button size="xs" variant="ghost" className="text-destructive" onClick={() => onAction(vm, "power-off")} title="Stop (force power off)">
                                <Square className="h-3.5 w-3.5 fill-current" />
                              </Button>
                              <Button size="xs" variant="ghost" className="text-destructive" onClick={() => onAction(vm, "hard-reset")} title="Hard reset">
                                <RotateCcw className="h-3.5 w-3.5" />
                              </Button>
                              <Button size="xs" variant="outline" onClick={() => onStats(vm)} title="Stats">
                                <Activity className="h-3.5 w-3.5" />
                              </Button>
                              <Button size="xs" variant="outline" onClick={() => onConsole(vm)} title="VNC console">
                                <MonitorPlay className="h-3.5 w-3.5" />
                              </Button>
                              <Button size="xs" variant="outline" onClick={() => onEditXml(vm)} title="Edit XML (virsh edit)">
                                <FileCode className="h-3.5 w-3.5" />
                              </Button>
                              <Button size="xs" variant="outline" onClick={() => onExportXml(vm)} title="Export XML (virsh dumpxml)">
                                <Download className="h-3.5 w-3.5" />
                              </Button>
                            </>
                          ) : (
                            <>
                              <Button size="xs" variant="ghost" disabled={vm.state === "paused"} onClick={() => onAction(vm, "power-on")} title="Power on">
                                <Play className="h-3.5 w-3.5" />
                              </Button>
                              {vm.state === "paused" && (
                                <Button size="xs" variant="ghost" className="text-destructive" onClick={() => onAction(vm, "power-off")} title="Stop (force power off)">
                                  <Square className="h-3.5 w-3.5 fill-current" />
                                </Button>
                              )}
                              <Button size="xs" variant="outline" onClick={() => onStats(vm)} title="Stats">
                                <Activity className="h-3.5 w-3.5" />
                              </Button>
                              <Button size="xs" variant="outline" disabled title="VM not running">
                                <MonitorPlay className="h-3.5 w-3.5" />
                              </Button>
                              <Button size="xs" variant="outline" onClick={() => onEditXml(vm)} title="Edit XML (virsh edit)">
                                <FileCode className="h-3.5 w-3.5" />
                              </Button>
                              <Button size="xs" variant="outline" onClick={() => onExportXml(vm)} title="Export XML (virsh dumpxml)">
                                <Download className="h-3.5 w-3.5" />
                              </Button>
                            </>
                          )}
                          {isBusy && <Spinner className="text-muted-foreground" />}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
