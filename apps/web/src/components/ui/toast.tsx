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
  success: "border-emerald-200 bg-white/95 text-emerald-800 shadow-[0_18px_40px_-12px_rgba(4,120,87,0.35)]",
  error: "border-red-200 bg-white/95 text-red-700 shadow-[0_18px_40px_-12px_rgba(220,38,38,0.35)]",
};

const icons: Record<ToastKind, React.ReactNode> = {
  success: <path className="draw" d="M5 12.5l4.5 4.5L19 7.5" />,
  error: <path className="draw" d="M7 7l10 10M17 7L7 17" />,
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
      className={`pop-in pointer-events-auto flex w-full max-w-md items-start gap-3 rounded-2xl border p-4 backdrop-blur ${toast.kind === "error" ? "shake" : ""} ${styles[toast.kind]}`}
    >
      <span aria-hidden className={`grid size-7 shrink-0 place-items-center rounded-full text-white ${toast.kind === "success" ? "bg-emerald-600" : "bg-red-600"}`}>
        <svg viewBox="0 0 24 24" className="size-4" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round">
          {icons[toast.kind]}
        </svg>
      </span>
      <p className="flex-1 pt-0.5 text-sm font-medium">{toast.message}</p>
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
