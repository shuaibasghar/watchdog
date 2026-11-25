"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

type ToastKind = "success" | "error";
type ToastItem = { id: number; kind: ToastKind; message: string };

/** Success boxes hide on their own after this long. Error boxes stay until closed. */
const SUCCESS_DISPLAY_MS = 3500;
/** Keep a runaway loop from filling the screen with boxes. */
const MAX_TOASTS = 4;

type ToastApi = {
  success: (message: string) => void;
  error: (message: string) => void;
};

const ToastContext = createContext<ToastApi | null>(null);

export function useToast(): ToastApi {
  const api = useContext(ToastContext);
  if (!api) throw new Error("useToast must be used inside <ToastProvider>");
  return api;
}

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const nextId = useRef(0);

  const dismiss = useCallback((id: number) => {
    setToasts((current) => current.filter((toast) => toast.id !== id));
  }, []);

  const show = useCallback((kind: ToastKind, message: string) => {
    const id = nextId.current++;
    setToasts((current) => [...current, { id, kind, message }].slice(-MAX_TOASTS));
  }, []);

  // Stable object, so components that call useToast() do not re-render for every new toast.
  const api = useMemo<ToastApi>(
    () => ({ success: (message) => show("success", message), error: (message) => show("error", message) }),
    [show],
  );

  return (
    <ToastContext.Provider value={api}>
      {children}
      <div
        aria-live="polite"
        className="pointer-events-none fixed inset-x-0 top-4 z-50 flex flex-col items-center gap-3 px-4"
      >
        {toasts.map((toast) => (
          <ToastBox key={toast.id} toast={toast} onClose={dismiss} />
        ))}
      </div>
    </ToastContext.Provider>
  );
}

const styles: Record<ToastKind, string> = {
  success: "border-neon-green/40 bg-[rgba(0,40,28,0.92)] text-neon-green shadow-[0_0_24px_rgba(0,255,157,0.15)]",
  error: "border-neon-red/40 bg-[rgba(48,8,16,0.92)] text-neon-red shadow-[0_0_24px_rgba(255,59,92,0.18)]",
};

function ToastBox({ toast, onClose }: { toast: ToastItem; onClose: (id: number) => void }) {
  useEffect(() => {
    if (toast.kind !== "success") return;
    const timer = setTimeout(() => onClose(toast.id), SUCCESS_DISPLAY_MS);
    return () => clearTimeout(timer);
  }, [toast.id, toast.kind, onClose]);

  return (
    <div
      role={toast.kind === "error" ? "alert" : "status"}
      className={`pointer-events-auto flex w-full max-w-md items-start gap-3 rounded-xl border p-4 shadow-lg ${styles[toast.kind]}`}
    >
      <p className="flex-1 text-sm font-medium">{toast.message}</p>
      <button
        type="button"
        onClick={() => onClose(toast.id)}
        aria-label="Close"
        className="-m-1 rounded p-1 text-lg leading-none opacity-70 hover:opacity-100"
      >
        &times;
      </button>
    </div>
  );
}
