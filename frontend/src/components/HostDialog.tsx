import { useEffect, useState, type ReactNode } from "react";
import { Check, Copy } from "lucide-react";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Spinner } from "@/components/ui/misc";
import { toast } from "@/components/ui/toast";
import { api } from "@/api";
import type { HostForm, HostKeyScan } from "@/types";

const EMPTY: HostForm = { name: "", kind: "ssh", address: "", port: "", username: "", password: "", private_key: "" };

function Field({ label, hint, children }: { label: string; hint?: ReactNode; children: ReactNode }) {
  return (
    <div className="space-y-1">
      <label className="text-sm font-medium">{label}</label>
      {children}
      {hint && <p className="text-[12px] text-muted-foreground">{hint}</p>}
    </div>
  );
}

const SELECT = "h-9 w-full rounded-md border bg-background px-3 text-sm";

/** Add a host, or edit one that was added here (editName). */
export function HostDialog({
  open,
  editName,
  onOpenChange,
  onSaved,
}: {
  open: boolean;
  editName: string | null;
  onOpenChange: (v: boolean) => void;
  onSaved: (name: string) => void;
}) {
  const [form, setForm] = useState<HostForm>(EMPTY);
  const [scan, setScan] = useState<HostKeyScan | null>(null);
  const [trusted, setTrusted] = useState(false);
  const [ownKey, setOwnKey] = useState(false);
  const [hasOwnKey, setHasOwnKey] = useState(false);
  const [passwordSet, setPasswordSet] = useState(false);
  const [publicKey, setPublicKey] = useState("");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [result, setResult] = useState("");
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!open) return;
    setForm(EMPTY);
    setScan(null);
    setTrusted(false);
    setOwnKey(false);
    setHasOwnKey(false);
    setPasswordSet(false);
    setError("");
    setResult("");
    setCopied(false);
    api.publicKey().then((r) => setPublicKey(r.public_key)).catch((e) => setError(e.message));
    if (editName)
      api
        .getHost(editName)
        .then((h) => {
          setForm({ ...EMPTY, ...h, port: h.port ? String(h.port) : "" });
          setHasOwnKey(h.own_key);
          setOwnKey(h.own_key);
          setPasswordSet(h.password_set);
        })
        .catch((e) => setError(e.message));
  }, [open, editName]);

  function set(p: Partial<HostForm>) {
    setForm((f) => ({ ...f, ...p }));
    setResult("");
    setError("");
    // A different target means a different host key.
    if ("address" in p || "port" in p || "kind" in p) {
      setScan(null);
      setTrusted(false);
    }
  }

  const ssh = form.kind === "ssh";

  function payload() {
    return {
      ...form,
      private_key: ssh && ownKey ? form.private_key : "",
      keep_key: ssh && ownKey && hasOwnKey && !form.private_key,
      fingerprints: trusted && scan ? scan.keys.map((k) => k.fingerprint) : [],
    };
  }

  async function run(what: string, fn: () => Promise<void>) {
    setBusy(what);
    setError("");
    setResult("");
    try {
      await fn();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy("");
    }
  }

  const fetchKey = () =>
    run("scan", async () => {
      const s = await api.scanHost(form.address, form.port);
      setScan(s);
      setTrusted(s.status === "trusted");
    });

  const test = () =>
    run("test", async () => {
      const r = await api.testHost(payload());
      setResult(`Connected: ${r.hostname} · libvirt ${r.libvirt_version} · ${r.vms} VMs`);
    });

  const save = () =>
    run("save", async () => {
      await api.saveHost(payload(), !!editName);
      toast({ title: editName ? `Saved ${form.name}` : `Added ${form.name}` });
      onSaved(form.name);
      onOpenChange(false);
    });

  const ready =
    !!form.name && (form.kind === "local" || !!form.address) && (!ssh || (trusted && !!scan));

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-2xl w-[96vw] max-h-[90vh] overflow-auto">
        <DialogHeader>
          <DialogTitle>{editName ? `Edit host ${editName}` : "Add host"}</DialogTitle>
          <DialogDescription className="sr-only">Connection settings of a libvirt host</DialogDescription>
        </DialogHeader>

        <div className="space-y-4">
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Name">
              <Input value={form.name} disabled={!!editName} onChange={(e) => set({ name: e.target.value })} />
            </Field>
            <Field label="Connection">
              <select
                className={SELECT}
                value={form.kind}
                onChange={(e) => set({ kind: e.target.value as HostForm["kind"] })}
              >
                <option value="ssh">SSH (qemu+ssh)</option>
                <option value="tcp-sasl">TCP with SASL password (qemu+tcp)</option>
                <option value="tcp-none">TCP without authentication (qemu+tcp)</option>
                <option value="local">Local socket (this machine)</option>
              </select>
            </Field>
          </div>

          {form.kind !== "local" && (
            <div className="grid gap-4 sm:grid-cols-[1fr_120px]">
              <Field label="Address">
                <Input
                  value={form.address}
                  placeholder="host name or IP"
                  onChange={(e) => set({ address: e.target.value.trim() })}
                />
              </Field>
              <Field label="Port">
                <Input
                  value={form.port}
                  placeholder={ssh ? "22" : "16509"}
                  onChange={(e) => set({ port: e.target.value.replace(/\D/g, "") })}
                />
              </Field>
            </div>
          )}

          {(ssh || form.kind === "tcp-sasl") && (
            <div className="grid gap-4 sm:grid-cols-2">
              <Field label="User name">
                <Input
                  value={form.username}
                  placeholder={ssh ? "root" : ""}
                  onChange={(e) => set({ username: e.target.value.trim() })}
                />
              </Field>
              {form.kind === "tcp-sasl" && (
                <Field label="Password">
                  <Input
                    type="password"
                    autoComplete="new-password"
                    value={form.password}
                    placeholder={passwordSet ? "unchanged" : ""}
                    onChange={(e) => set({ password: e.target.value })}
                  />
                </Field>
              )}
            </div>
          )}

          {ssh && (
            <>
              <div className="rounded-md border p-3 space-y-2">
                <label className="flex items-center gap-2 text-sm">
                  <input type="checkbox" checked={ownKey} onChange={(e) => setOwnKey(e.target.checked)} />
                  Use my own private key instead of Webvirt's key
                </label>
                {ownKey ? (
                  <textarea
                    className="w-full h-28 rounded-md border bg-background p-2 font-mono text-[12px]"
                    placeholder={
                      hasOwnKey
                        ? "A key is stored. Paste a new one only to replace it."
                        : "-----BEGIN OPENSSH PRIVATE KEY----- (without passphrase)"
                    }
                    value={form.private_key}
                    onChange={(e) => set({ private_key: e.target.value })}
                  />
                ) : (
                  <>
                    <p className="text-[12px] text-muted-foreground">
                      Add this public key to <span className="font-mono">~/.ssh/authorized_keys</span> of the SSH
                      user on the host:
                    </p>
                    <div className="flex gap-2 items-start">
                      <code className="flex-1 break-all rounded bg-muted p-2 text-[12px]">{publicKey || "…"}</code>
                      <Button
                        size="xs"
                        variant="outline"
                        title="Copy"
                        onClick={() => {
                          // clipboard is unavailable on plain http: then the text is selected by hand
                          navigator.clipboard?.writeText(publicKey).then(() => setCopied(true));
                        }}
                      >
                        {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
                      </Button>
                    </div>
                  </>
                )}
              </div>

              <div className="rounded-md border p-3 space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-sm font-medium">Host key</span>
                  <Button size="xs" variant="outline" disabled={!form.address || !!busy} onClick={fetchKey}>
                    {busy === "scan" && <Spinner />} Fetch host key
                  </Button>
                </div>
                {scan && (
                  <>
                    {scan.status === "changed" && (
                      <p className="text-sm text-destructive">The host key differs from the one trusted before.</p>
                    )}
                    {scan.keys.map((k) => (
                      <div key={k.fingerprint} className="font-mono text-[12px] break-all">
                        {k.type} {k.fingerprint}
                      </div>
                    ))}
                    <label className="flex items-center gap-2 text-sm">
                      <input type="checkbox" checked={trusted} onChange={(e) => setTrusted(e.target.checked)} />
                      I trust this key
                    </label>
                  </>
                )}
              </div>
            </>
          )}

          {error && <p className="text-sm text-destructive break-words">{error}</p>}
          {result && <p className="text-sm text-emerald-600">{result}</p>}

          <div className="flex justify-end gap-2">
            <Button size="sm" variant="outline" disabled={!ready || !!busy} onClick={test}>
              {busy === "test" && <Spinner />} Test connection
            </Button>
            <Button size="sm" disabled={!ready || !!busy} onClick={save}>
              {busy === "save" && <Spinner />} {editName ? "Save" : "Add host"}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
