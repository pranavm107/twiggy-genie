import { createContext, useContext } from "react";

export interface ToastItem {
  id: number;
  type: "success" | "error" | "info";
  message: string;
}

export interface ToastContextValue {
  showToast: (message: string, type?: ToastItem["type"]) => void;
}

export const ToastContext = createContext<ToastContextValue | null>(null);

export function useToast() {
  const ctx = useContext(ToastContext);
  if (!ctx) {
    return { showToast: () => {} };
  }
  return ctx;
}

