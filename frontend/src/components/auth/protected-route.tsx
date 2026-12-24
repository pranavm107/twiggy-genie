import type { ReactNode } from "react";
import { Navigate, useLocation } from "react-router-dom";
import { useAuthStore } from "@/stores/auth-store";

interface ProtectedRouteProps {
  children: ReactNode;
}

/**
 * Client-side navigation guard for authenticated UX.
 * Backend endpoints independently enforce authentication and ownership.
 */
export function ProtectedRoute({ children }: ProtectedRouteProps) {
  const { accessToken, isBootstrapping } = useAuthStore();
  const location = useLocation();

  if (isBootstrapping) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-porcelain text-sm text-espresso/70">
        Verifying your session…
      </div>
    );
  }

  if (!accessToken) {
    return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  }

  return <>{children}</>;
}

