import type {
  ActionResult,
  HostStatus,
  MeResponse,
  HostResources,
  NewVmSpec,
  PoolVolume,
  VmDetails,
  VmInfo,
  VmStats,
  VncSession,
  OsEntry,
  HostForm,
  HostKeyScan,
  HostTestResult,
} from "./types";

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers: { "Content-Type": "application/json", ...(init?.headers || {}) },
    credentials: "include",
  });
  if (res.status === 401) {
    // Not authenticated — let the app redirect to /login (which 302s to the IdP).
    throw new ApiError(401, "unauthenticated");
  }
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const j = await res.json();
      detail = j.detail || JSON.stringify(j);
    } catch {
      /* ignore */
    }
    throw new ApiError(res.status, detail);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export const api = {
  me: () => req<MeResponse>("/api/me"),
  hosts: () => req<{ hosts: HostStatus[]; can_manage?: boolean }>("/api/hosts"),
  publicKey: () => req<{ public_key: string }>("/api/admin/public-key"),
  getHost: (name: string) =>
    req<Omit<HostForm, "port" | "password" | "private_key"> & { port?: number; own_key: boolean; password_set: boolean }>(
      `/api/admin/hosts/${encodeURIComponent(name)}`
    ),
  scanHost: (address: string, port: string) =>
    req<HostKeyScan>("/api/admin/scan", { method: "POST", body: JSON.stringify({ address, port }) }),
  testHost: (form: object) =>
    req<HostTestResult>("/api/admin/test", { method: "POST", body: JSON.stringify(form) }),
  saveHost: (form: object, replace: boolean) =>
    req<HostTestResult>("/api/admin/hosts", { method: "POST", body: JSON.stringify({ ...form, replace }) }),
  deleteHost: (name: string) =>
    req<{ ok: boolean }>(`/api/admin/hosts/${encodeURIComponent(name)}`, { method: "DELETE" }),
  vms: (host: string) => req<{ host: string; vms: VmInfo[] }>(`/api/hosts/${encodeURIComponent(host)}/vms`),
  stats: (host: string, vm: string) =>
    req<VmStats>(`/api/hosts/${encodeURIComponent(host)}/vms/${encodeURIComponent(vm)}/stats`),
  action: (host: string, vm: string, action: string) =>
    req<ActionResult>(
      `/api/hosts/${encodeURIComponent(host)}/vms/${encodeURIComponent(vm)}/${action}`,
      { method: "POST" }
    ),
  openVnc: (host: string, vm: string) =>
    req<VncSession>(
      `/api/hosts/${encodeURIComponent(host)}/vms/${encodeURIComponent(vm)}/vnc`,
      { method: "POST" }
    ),
  details: (host: string, vm: string) =>
    req<VmDetails>(`/api/hosts/${encodeURIComponent(host)}/vms/${encodeURIComponent(vm)}/details`),
  osinfo: () => req<{ available: boolean; os: OsEntry[] }>(`/api/osinfo`),
  resources: (host: string) => req<HostResources>(`/api/hosts/${encodeURIComponent(host)}/resources`),
  poolVolumes: (host: string, pool: string) =>
    req<{ volumes: PoolVolume[] }>(
      `/api/hosts/${encodeURIComponent(host)}/pools/${encodeURIComponent(pool)}/volumes`
    ),
  previewVm: (host: string, spec: NewVmSpec) =>
    req<{ xml: string; volume: string | null }>(`/api/hosts/${encodeURIComponent(host)}/vms/preview`, {
      method: "POST",
      body: JSON.stringify(spec),
    }),
  createVm: (host: string, spec: NewVmSpec) =>
    req<{ ok: boolean; name: string; started: boolean; warning: string }>(
      `/api/hosts/${encodeURIComponent(host)}/vms`,
      { method: "POST", body: JSON.stringify(spec) }
    ),
  getXml: (host: string, vm: string) =>
    req<{ host: string; vm: string; xml: string }>(
      `/api/hosts/${encodeURIComponent(host)}/vms/${encodeURIComponent(vm)}/xml`
    ),
  dumpXml: (host: string, vm: string) =>
    req<{ host: string; vm: string; xml: string }>(
      `/api/hosts/${encodeURIComponent(host)}/vms/${encodeURIComponent(vm)}/xml?live=1`
    ),
  saveXml: (host: string, vm: string, xml: string) =>
    req<{ ok: boolean; name?: string }>(
      `/api/hosts/${encodeURIComponent(host)}/vms/${encodeURIComponent(vm)}/xml`,
      { method: "PUT", body: JSON.stringify({ xml }) }
    ),
  defineXml: (host: string, xml: string) =>
    req<{ ok: boolean; name?: string; uuid?: string }>(
      `/api/hosts/${encodeURIComponent(host)}/define-xml`,
      { method: "POST", body: JSON.stringify({ xml }) }
    ),
};

export function redirectToLogin() {
  // /login is a backend route that 302s to the IdP authorization endpoint.
  window.location.href = "/login";
}
