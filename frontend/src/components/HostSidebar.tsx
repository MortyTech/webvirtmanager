import { ChevronRight, LayoutList, Pencil, Plus, Server, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import type { HostStatus } from "@/types";
import { cn, formatKiB } from "@/lib/utils";

export function HostSidebar({
  hosts,
  selected,
  onSelect,
  allView,
  onAllView,
  canManage,
  onAdd,
  onEdit,
  onRemove,
}: {
  hosts: HostStatus[];
  selected: string;
  onSelect: (host: string) => void;
  allView: boolean;
  onAllView: () => void;
  canManage: boolean;
  onAdd: () => void;
  onEdit: (host: string) => void;
  onRemove: (host: string) => void;
}) {
  const reachable = hosts.filter((h) => h.reachable).length;
  return (
    <Card className="h-fit">
      <CardHeader className="pb-3">
        <CardTitle className="flex items-center gap-2 text-sm">
          <Server className="h-4 w-4" /> Hosts
          <Badge variant="secondary" className="ml-auto text-[12px]">
            {reachable}/{hosts.length}
          </Badge>
        </CardTitle>
      </CardHeader>
      <CardContent className="p-2 pt-0">
        <div className="space-y-1">
          <button
            onClick={onAllView}
            aria-pressed={allView}
            className={cn(
              "w-full flex items-center gap-2 text-left rounded-lg px-3 py-2 transition-colors border text-sm font-medium",
              allView ? "bg-accent border-border" : "border-transparent hover:bg-accent/50"
            )}
          >
            <LayoutList className="h-4 w-4" /> All VMs
            <span className="ml-auto text-[13px] font-normal text-muted-foreground tabular-nums">
              {hosts.reduce((n, h) => n + (h.total_vms ?? 0), 0)}
            </span>
          </button>
          {hosts.map((h) => {
            const active = !allView && h.host === selected;
            return (
              <div key={h.host}>
              <button
                onClick={() => onSelect(h.host)}
                className={cn(
                  "w-full text-left rounded-lg px-3 py-2 transition-colors border",
                  active ? "bg-accent border-border" : "border-transparent hover:bg-accent/50"
                )}
              >
                <div className="flex items-center gap-2">
                  <span
                    className={cn(
                      "h-2 w-2 rounded-full",
                      h.reachable ? "bg-emerald-500" : "bg-zinc-400"
                    )}
                  />
                  <span className="font-medium text-sm">{h.host}</span>
                  <ChevronRight
                    className={cn(
                      "h-3.5 w-3.5 ml-auto text-muted-foreground transition-transform",
                      active && "rotate-90"
                    )}
                  />
                </div>
                <div className="mt-1 text-[13px] text-muted-foreground truncate">{h.uri}</div>
                {h.reachable ? (
                  <div className="mt-1 text-[13px] text-muted-foreground">
                    {h.cpus} vCPU · {h.memory_kib ? formatKiB(h.memory_kib) : "?"} ·{" "}
                    {h.total_vms ?? 0} VMs
                  </div>
                ) : (
                  <div className="mt-1 text-[13px] text-muted-foreground truncate">
                    {h.error || "unreachable"}
                  </div>
                )}
              </button>
              {canManage && h.managed && active && (
                <div className="flex justify-end gap-1 px-1 pt-1">
                  <Button size="xs" variant="ghost" onClick={() => onEdit(h.host)}>
                    <Pencil className="h-3.5 w-3.5" /> Edit
                  </Button>
                  <Button size="xs" variant="ghost" onClick={() => onRemove(h.host)}>
                    <Trash2 className="h-3.5 w-3.5" /> Remove
                  </Button>
                </div>
              )}
              </div>
            );
          })}
        </div>
        {canManage && (
          <Button size="sm" variant="outline" className="mt-2 w-full" onClick={onAdd}>
            <Plus className="h-3.5 w-3.5" /> Add host
          </Button>
        )}
      </CardContent>
    </Card>
  );
}
