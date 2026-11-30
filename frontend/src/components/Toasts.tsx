import { createContext, useCallback, useContext, useState, type ReactNode } from "react";
import { AlertTriangle, CheckCircle2, Info, XCircle } from "lucide-react";

type Kind = "good" | "info" | "warning" | "critical";
interface Toast { id: number; kind: Kind; title: string; body?: string }

const ToastContext = createContext<(kind: Kind, title: string, body?: string) => void>(() => {});
const ICON = { good: <CheckCircle2 color="var(--good)" />, info: <Info color="var(--accent)" />,
  warning: <AlertTriangle color="var(--warning)" />, critical: <XCircle color="var(--critical)" /> };

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const push = useCallback((kind: Kind, title: string, body?: string) => {
    const id = Date.now() + Math.random();
    setToasts((t) => [...t.slice(-3), { id, kind, title, body }]);
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), 5000);
  }, []);
  return (
    <ToastContext.Provider value={push}>
      {children}
      <div className="toasts" role="status" aria-live="polite">
        {toasts.map((t) => (
          <div className="toast" key={t.id}>{ICON[t.kind]}<div><b>{t.title}</b>{t.body && <div className="t2">{t.body}</div>}</div></div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}

export const useToast = () => useContext(ToastContext);
