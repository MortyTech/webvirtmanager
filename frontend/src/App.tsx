import { useCallback, useEffect, useRef, useState } from "react";
import { MonitorPlay, RefreshCw, ShieldCheck, Server } from "lucide-react";
import { HostSidebar } from "@/components/HostSidebar";
import { HostDialog } from "@/components/HostDialog";
import { VmTable } from "@/components/VmTable";
import { VmStatsSheet } from "@/components/VmStatsSheet";
import { VmDetailsDialog } from "@/components/VmDetailsDialog";
import { VncConsole } from "@/components/VncConsole";
import { XmlEditor } from "@/components/XmlEditor";
import { DefineVmDialog } from "@/components/DefineVmDialog";
import { CreateVmWizard } from "@/components/CreateVmWizard";
import { UserMenu } from "@/components/UserMenu";
import { ThemeToggle } from "@/components/ThemeToggle";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Toaster, toast } from "@/components/ui/toast";
import { Spinner } from "@/components/ui/misc";
import { api, redirectToLogin, ApiError } from "@/api";
import { usePolling } from "@/hooks/usePolling";
import type { HostStatus, MeResponse, VmRow } from "@/types";

export default function App() {
  const [me, setMe] = useState<MeResponse | null>(null);
  const [meLoading, setMeLoading] = useState(true);

  // Host list: polled on a slow cadence (separate from VM stats).
  const hostsPoll = usePolling<{ hosts: HostStatus[]; can_manage?: boolean }>(() => api.hosts(), 30, {
    enabled: !!me,
  });

  const [selectedHost, setSelectedHost] = useState<string>("");
  const [vmList, setVmList] = useState<VmRow[]>([]);
  const [allView, setAllView] = useState(() => localStorage.getItem("webvirt.view") === "all");
  const [vmLoading, setVmLoading] = useState(false);
  const [busyKey, setBusyKey] = useState<string | null>(null);

  const [statsVm, setStatsVm] = useState<VmRow | null>(null);
  const [statsOpen, setStatsOpen] = useState(false);
  const [detailsVm, setDetailsVm] = useState<VmRow | null>(null);
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [vncVm, setVncVm] = useState<VmRow | null>(null);
  const [vncOpen, setVncOpen] = useState(false);
  const [xmlVm, setXmlVm] = useState<VmRow | null>(null);
  const [xmlOpen, setXmlOpen] = useState(false);
  const [defineOpen, setDefineOpen] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const [hostDialog, setHostDialog] = useState<{ open: boolean; edit: string | null }>({ open: false, edit: null });

  // ---- bootstrap: /api/me --------------------------------------------------
  useEffect(() => {
    (async () => {
      try {
        const m = await api.me();
        setMe(m);
      } catch (e) {
        if (e instanceof ApiError && e.status === 401) {
          redirectToLogin();
          return;
        }
      } finally {
        setMeLoading(false);
      }
    })();
  }, []);

  // Keep a host selected as the list loads/changes.
  useEffect(() => {
    const h = hostsPoll.data?.hosts ?? [];
    if (h.length && (!selectedHost || !h.some((x) => x.host === selectedHost))) {
      setSelectedHost(h[0].host);
    }
  }, [hostsPoll.data, selectedHost]);

  // ---- VM list: one host, or every reachable host ("All VMs") -------------
  const hosts = hostsPoll.data?.hosts ?? [];
  // The hosts to list, as a string so the effect only re-runs when they change.
  const targets = allView
    ? hosts.filter((h) => h.reachable).map((h) => h.host).join("\n")
    : selectedHost;
  const listSeq = useRef(0);

  const refreshVmList = useCallback(async () => {
    const seq = ++listSeq.current; // a slower, older request must not win
    const names = targets ? targets.split("\n") : [];
    setVmLoading(names.length > 0);
    const results = await Promise.allSettled(names.map((n) => api.vms(n)));
    if (seq !== listSeq.current) return;
    setVmList(
      results.flatMap((r, i) => (r.status === "fulfilled" ? r.value.vms.map((v) => ({ ...v, host: names[i] })) : []))
    );
    setVmLoading(false);
    results.forEach((r, i) => {
      if (r.status === "rejected")
        toast({
          title: `Failed to load VMs of ${names[i]}`,
          description: r.reason instanceof Error ? r.reason.message : String(r.reason),
          variant: "error",
        });
    });
  }, [targets]);
  const refreshRef = useRef(refreshVmList);
  refreshRef.current = refreshVmList;

  useEffect(() => {
    setVmList([]);
    refreshVmList();
    const id = setInterval(refreshVmList, 15_000);
    return () => clearInterval(id);
  }, [refreshVmList]);

  function showView(all: boolean) {
    setAllView(all);
    localStorage.setItem("webvirt.view", all ? "all" : "host");
  }

  // ---- actions ------------------------------------------------------------
  async function handleExportXml(vm: VmRow) {
    const key = `${vm.host}:${vm.name}`;
    setBusyKey(key);
    try {
      const r = await api.dumpXml(vm.host, vm.name);
      const blob = new Blob([r.xml], { type: "application/xml;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${vm.name}.xml`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      toast({ title: `Exported ${vm.name}.xml`, description: `${vm.host} · virsh dumpxml (live)` });
    } catch (e) {
      toast({ title: `Export failed`, description: e instanceof Error ? e.message : String(e), variant: "error" });
    } finally {
      setBusyKey(null);
    }
  }

  async function handleAction(vm: VmRow, action: string) {
    const key = `${vm.host}:${vm.name}`;
    setBusyKey(key);
    toast({ title: `${action} → ${vm.name}`, description: `Dispatched to ${vm.host} via libvirt` });
    try {
      await api.action(vm.host, vm.name, action);
      // refresh VM list to reflect new state shortly after
      setTimeout(() => refreshRef.current(), 800);
    } catch (e) {
      toast({ title: `Action failed`, description: e instanceof Error ? e.message : String(e), variant: "error" });
    } finally {
      setBusyKey(null);
    }
  }

  async function handleRemoveHost(name: string) {
    if (!window.confirm(`Remove host "${name}" from Webvirt? Its VMs are not touched.`)) return;
    try {
      await api.deleteHost(name);
      toast({ title: `Removed ${name}` });
      hostsPoll.refresh();
    } catch (e) {
      toast({ title: "Remove failed", description: e instanceof Error ? e.message : String(e), variant: "error" });
    }
  }

  function handleLogout() {
    // Backend /logout destroys the local session and 302s to the IdP end-session endpoint.
    window.location.href = "/logout";
  }

  // ---- render -------------------------------------------------------------
  const selectedHostObj = hosts.find((h) => h.host === selectedHost) || null;

  if (meLoading) {
    return (
      <div className="min-h-screen flex items-center justify-center">
        <Spinner className="h-6 w-6 text-muted-foreground" />
      </div>
    );
  }

  return (
    <div className="min-h-screen flex flex-col bg-muted/30">
      <header className="sticky top-0 z-40 border-b bg-background/80 backdrop-blur supports-[backdrop-filter]:bg-background/60">
        <div className="mx-auto max-w-7xl px-4 sm:px-6 h-14 flex items-center gap-3">
          <div className="flex items-center gap-2">
            <div className="h-8 w-8 rounded-lg bg-emerald-600 flex items-center justify-center text-white">
              <MonitorPlay className="h-4.5 w-4.5" />
            </div>
            <div className="leading-tight">
              <div className="font-semibold text-sm">Webvirt</div>
              <div className="text-[13px] text-muted-foreground -mt-0.5">web virt-manager</div>
            </div>
          </div>

          {me?.auth_enabled ? (
            <Badge variant="secondary" className="hidden sm:inline-flex text-[12px] gap-1 ml-1">
              <ShieldCheck className="h-3 w-3" /> {me.auth_mode === "local" ? "local login" : "OIDC"}
            </Badge>
          ) : (
            <Badge variant="secondary" className="hidden sm:inline-flex text-[12px] gap-1 ml-1">
              <Server className="h-3 w-3" /> no-auth
            </Badge>
          )}

          <div className="ml-auto flex items-center gap-2">
            <Button variant="outline" size="sm" className="h-8" onClick={() => hostsPoll.refresh()}>
              <RefreshCw className="h-3.5 w-3.5 mr-1" /> Refresh hosts
            </Button>
            <ThemeToggle />
            {me?.auth_enabled && <UserMenu me={me} onLogout={handleLogout} />}
          </div>
        </div>
      </header>

      <main className="flex-1 mx-auto w-full max-w-7xl px-4 sm:px-6 py-4">
        <div className="grid gap-4 lg:grid-cols-[300px_1fr]">
          <HostSidebar
            hosts={hosts}
            selected={selectedHost}
            onSelect={(name) => {
              setSelectedHost(name);
              showView(false);
            }}
            allView={allView}
            onAllView={() => showView(true)}
            canManage={!!hostsPoll.data?.can_manage}
            onAdd={() => setHostDialog({ open: true, edit: null })}
            onEdit={(name) => setHostDialog({ open: true, edit: name })}
            onRemove={handleRemoveHost}
          />
          <VmTable
            host={selectedHostObj}
            allHosts={allView ? hosts : null}
            vms={vmList}
            loading={vmLoading}
            onAction={handleAction}
            onStats={(vm) => {
              setStatsVm(vm);
              setStatsOpen(true);
            }}
            onDetails={(vm) => {
              setDetailsVm(vm);
              setDetailsOpen(true);
            }}
            onConsole={(vm) => {
              setVncVm(vm);
              setVncOpen(true);
            }}
            onEditXml={(vm) => {
              setXmlVm(vm);
              setXmlOpen(true);
            }}
            onExportXml={handleExportXml}
            onImportXml={() => setDefineOpen(true)}
            onCreateVm={() => setCreateOpen(true)}
            busyKey={busyKey}
          />
        </div>
      </main>

      <footer className="mt-auto border-t bg-background">
        <div className="mx-auto max-w-7xl px-4 sm:px-6 py-4 flex flex-col sm:flex-row items-center justify-between gap-2 text-[14px] text-muted-foreground">
          <div className="flex items-center gap-2">
            <MonitorPlay className="h-3.5 w-3.5 text-emerald-600" />
            <span>Webvirt — manage your KVM virtual machines from the browser</span>
          </div>
        </div>
      </footer>

      <VmStatsSheet host={statsVm?.host ?? ""} vm={statsVm} open={statsOpen} onOpenChange={setStatsOpen} />
      <VmDetailsDialog host={detailsVm?.host ?? ""} vm={detailsVm} open={detailsOpen} onOpenChange={setDetailsOpen} />
      <VncConsole host={vncVm?.host ?? ""} vm={vncVm} open={vncOpen} onOpenChange={setVncOpen} />
      <XmlEditor host={xmlVm?.host ?? ""} vm={xmlVm} open={xmlOpen} onOpenChange={setXmlOpen} />
      <DefineVmDialog host={selectedHost} open={defineOpen} onOpenChange={setDefineOpen} onDefined={refreshVmList} />
      <CreateVmWizard host={selectedHost} open={createOpen} onOpenChange={setCreateOpen} onCreated={refreshVmList} />
      <HostDialog
        open={hostDialog.open}
        editName={hostDialog.edit}
        onOpenChange={(open) => setHostDialog((d) => ({ ...d, open }))}
        onSaved={(name) => {
          setSelectedHost(name);
          hostsPoll.refresh();
        }}
      />
      <Toaster />
    </div>
  );
}
