import { useEffect, useRef, useState } from "react";
import {
  Expand,
  ExternalLink,
  Keyboard,
  Loader2,
  Lock,
  Maximize2,
  Minimize2,
  MonitorPlay,
  Shrink,
  Scaling,
} from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api, ApiError } from "@/api";
import type { VmInfo } from "@/types";
import type { RfbInstance } from "@novnc/novnc";

type Phase = "opening" | "connecting" | "connected" | "error" | "need-password";

/** Fit = scale the VM screen to the window; 1:1 = real size, scroll if larger. */
type Scale = "fit" | "native";
const SCALE_KEY = "webvirt.console.scale";
const loadScale = (): Scale => (localStorage.getItem(SCALE_KEY) === "native" ? "native" : "fit");

const TOOLBAR_BTN = "text-zinc-300 hover:text-zinc-100 hover:bg-zinc-800";

/** URL of the detached console window for a VM. */
export function consoleUrl(host: string, vm: string) {
  const u = new URL(window.location.href);
  u.search = new URLSearchParams({ console: vm, host }).toString();
  u.hash = "";
  return u.toString();
}

/**
 * Toolbar + noVNC screen, shared by the console dialog and the detached
 * console window. Connects while mounted, disconnects on unmount.
 */
function ConsoleView({
  host,
  vm,
  onDetach,
  extraButtons,
}: {
  host: string;
  vm: string;
  onDetach?: (size: { w: number; h: number } | null) => void;
  extraButtons?: React.ReactNode;
}) {
  const containerRef = useRef<HTMLDivElement>(null);
  const consoleAreaRef = useRef<HTMLDivElement>(null);
  const rfbRef = useRef<RfbInstance | null>(null);
  const [phase, setPhase] = useState<Phase>("opening");
  const [errMsg, setErrMsg] = useState("");
  const [password, setPassword] = useState("");
  const [scale, setScale] = useState<Scale>(loadScale);
  const [isFullscreen, setIsFullscreen] = useState(false);

  useEffect(() => {
    const onFs = () => setIsFullscreen(!!document.fullscreenElement);
    document.addEventListener("fullscreenchange", onFs);
    return () => document.removeEventListener("fullscreenchange", onFs);
  }, []);

  useEffect(() => {
    let cancelled = false;
    setPhase("opening");
    setErrMsg("");

    (async () => {
      try {
        const session = await api.openVnc(host, vm);
        if (cancelled) return;
        const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
        const url = `${proto}//${window.location.host}${session.path}`;
        setPhase("connecting");
        const RFB = (await import("@novnc/novnc")).default;
        if (cancelled || !containerRef.current) return;
        const rfb = new RFB(containerRef.current, url, {});
        rfbRef.current = rfb;
        rfb.scaleViewport = loadScale() === "fit";
        rfb.addEventListener("connect", () => {
          if (!cancelled) setPhase("connected");
        });
        rfb.addEventListener("disconnect", (ev: { detail?: { password?: boolean } }) => {
          if (cancelled) return;
          if (ev.detail?.password) {
            setPhase("need-password");
          } else {
            setPhase("error");
            setErrMsg("VNC session disconnected");
          }
        });
        rfb.addEventListener("credentialsrequired", () => {
          if (!cancelled) setPhase("need-password");
        });
      } catch (e) {
        if (cancelled) return;
        setPhase("error");
        setErrMsg(e instanceof ApiError ? e.message : String(e));
      }
    })();

    return () => {
      cancelled = true;
      try {
        rfbRef.current?.disconnect();
      } catch {
        /* ignore */
      }
      rfbRef.current = null;
      if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    };
  }, [vm, host]);

  function submitPassword() {
    if (rfbRef.current && password) {
      rfbRef.current.sendCredentials({ password });
      setPhase("connecting");
    }
  }

  function sendCtrlAltDel() {
    try {
      rfbRef.current?.sendCtrlAltDel();
    } catch {
      /* ignore */
    }
  }

  function toggleScale() {
    const next: Scale = scale === "fit" ? "native" : "fit";
    setScale(next);
    localStorage.setItem(SCALE_KEY, next);
    if (rfbRef.current) rfbRef.current.scaleViewport = next === "fit";
  }

  function toggleFullscreen() {
    const el = consoleAreaRef.current;
    if (!el) return;
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    else el.requestFullscreen().catch(() => {});
  }

  /** The VM's real screen size, used to size the detached window. */
  function screenSize() {
    const c = containerRef.current?.querySelector("canvas");
    return c && c.width > 0 ? { w: c.width, h: c.height } : null;
  }

  const connected = phase === "connected";

  return (
    <div className="flex flex-col flex-1 min-h-0">
      <div className="px-3 py-1.5 border-b border-zinc-800 bg-zinc-900 flex items-center gap-1.5 shrink-0">
        <Button
          size="xs"
          variant="secondary"
          onClick={sendCtrlAltDel}
          disabled={!connected}
          title="Send Ctrl+Alt+Del to the VM"
          className="text-zinc-100 bg-zinc-800 hover:bg-zinc-700 border-zinc-700"
        >
          <Keyboard className="h-3.5 w-3.5" /> Ctrl+Alt+Del
        </Button>
        <Button
          size="xs"
          variant="ghost"
          onClick={toggleScale}
          disabled={!connected}
          title={
            scale === "fit"
              ? "Fit: the screen is scaled to the window. Click for 1:1."
              : "1:1: real size, scroll when the window is smaller. Click to fit."
          }
          className={TOOLBAR_BTN}
        >
          <Scaling className="h-3.5 w-3.5" /> {scale === "fit" ? "Fit" : "1:1"}
        </Button>
        <div className="ml-auto flex items-center gap-1.5">
          {onDetach && (
            <Button
              size="xs"
              variant="ghost"
              onClick={() => onDetach(screenSize())}
              title="Open the console in its own window"
              className={TOOLBAR_BTN}
            >
              <ExternalLink className="h-3.5 w-3.5" /> Detach
            </Button>
          )}
          {extraButtons}
          <Button
            size="xs"
            variant="ghost"
            onClick={toggleFullscreen}
            disabled={!connected}
            title={isFullscreen ? "Exit fullscreen (Esc)" : "Fullscreen (Esc to exit)"}
            className={TOOLBAR_BTN}
          >
            {isFullscreen ? <Shrink className="h-3.5 w-3.5" /> : <Expand className="h-3.5 w-3.5" />}
            {isFullscreen ? "Exit" : "Fullscreen"}
          </Button>
        </div>
      </div>

      {/* Console area (also the fullscreen target). In 1:1 mode noVNC's own
          screen element scrolls when the VM screen is larger than this area. */}
      <div ref={consoleAreaRef} className="relative bg-black flex-1 min-h-0 overflow-hidden">
        <div ref={containerRef} className="absolute inset-0" />
        {phase !== "connected" && (
          <div className="absolute inset-0 flex flex-col items-center justify-center gap-3 text-zinc-300 bg-black/60">
            {phase === "opening" || phase === "connecting" ? (
              <>
                <Loader2 className="h-6 w-6 animate-spin text-emerald-400" />
                <span className="text-sm">
                  {phase === "opening" ? "Requesting a console session…" : "Connecting to the VM's screen…"}
                </span>
              </>
            ) : phase === "need-password" ? (
              <div className="flex flex-col items-center gap-2">
                <Lock className="h-5 w-5 text-amber-400" />
                <div className="text-sm">VNC password required</div>
                <div className="flex gap-2">
                  <Input
                    type="password"
                    autoFocus
                    placeholder="password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    onKeyDown={(e) => e.key === "Enter" && submitPassword()}
                    className="h-8 w-48 bg-zinc-900 border-zinc-700 text-zinc-100"
                  />
                  <Button size="sm" onClick={submitPassword}>
                    Submit
                  </Button>
                </div>
              </div>
            ) : (
              <div className="text-sm text-red-400 px-6 text-center max-w-md">
                {errMsg || "Failed to open VNC console"}
                <div className="text-xs text-zinc-500 mt-2">
                  Make sure the VM is running and has a VNC display.
                </div>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

/** Open (or focus) the detached console window for a VM. */
export function openDetachedConsole(host: string, vm: string, size: { w: number; h: number } | null) {
  const TOOLBAR_H = 40;
  const w = Math.min(size ? size.w : 1024, window.screen.availWidth - 40);
  const h = Math.min((size ? size.h : 768) + TOOLBAR_H, window.screen.availHeight - 60);
  // One window per VM: opening it again focuses the existing one.
  const name = `webvirt-console-${host}-${vm}`.replace(/[^A-Za-z0-9_-]/g, "_");
  const win = window.open(consoleUrl(host, vm), name, `popup,width=${w},height=${h}`);
  win?.focus();
  return !!win;
}

/** Console as a dialog inside the app. */
export function VncConsole({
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
  const [isMaximized, setIsMaximized] = useState(false);

  function detach(size: { w: number; h: number } | null) {
    if (!vm) return;
    // Close this console first so the VM's screen is not shared by two viewers.
    onOpenChange(false);
    openDetachedConsole(host, vm.name, size);
  }

  const contentClass = isMaximized
    ? "fixed inset-0 left-0 top-0 right-0 bottom-0 z-50 w-screen h-screen max-w-none translate-x-0 translate-y-0 p-0 rounded-none sm:rounded-none overflow-hidden gap-0 flex flex-col"
    : "sm:max-w-6xl w-[96vw] h-[88vh] p-0 overflow-hidden gap-0 flex flex-col";

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className={contentClass}>
        <DialogHeader className="px-4 py-2.5 border-b bg-zinc-900 shrink-0">
          <DialogTitle className="text-zinc-100 flex items-center gap-2 text-sm">
            <MonitorPlay className="h-4 w-4 text-emerald-400" />
            VNC console — {vm?.name}
            <span className="text-zinc-500 font-normal">· {host}</span>
          </DialogTitle>
          <DialogDescription className="sr-only">VNC console of the virtual machine</DialogDescription>
        </DialogHeader>
        {open && vm && (
          <ConsoleView
            host={host}
            vm={vm.name}
            onDetach={detach}
            extraButtons={
              <Button
                size="xs"
                variant="ghost"
                onClick={() => {
                  setIsMaximized((m) => !m);
                  setTimeout(() => window.dispatchEvent(new Event("resize")), 60);
                }}
                title={isMaximized ? "Restore" : "Fill the browser window"}
                className={TOOLBAR_BTN}
              >
                {isMaximized ? <Minimize2 className="h-3.5 w-3.5" /> : <Maximize2 className="h-3.5 w-3.5" />}
                {isMaximized ? "Restore" : "Maximize"}
              </Button>
            }
          />
        )}
      </DialogContent>
    </Dialog>
  );
}

/** Full-page console for the detached window (?console=<vm>&host=<host>). */
export function ConsolePage({ host, vm }: { host: string; vm: string }) {
  useEffect(() => {
    document.title = `${vm} — console`;
    document.documentElement.classList.add("dark");
  }, [vm]);
  return (
    <div className="h-screen w-screen flex flex-col bg-black text-zinc-100">
      <ConsoleView host={host} vm={vm} />
    </div>
  );
}
