import { create } from "zustand";

export interface AuthUser {
  id: string;
  email: string;
  display_name: string;
  status: string;
  created_at: string;
  last_login_at: string | null;
}

interface AuthState {
  accessToken: string | null;
  user: AuthUser | null;
  isBootstrapping: boolean;
  setSession: (accessToken: string, user: AuthUser) => void;
  setUser: (user: AuthUser) => void;
  clearSession: () => void;
  setBootstrapping: (value: boolean) => void;
}

/**
 * In-memory authentication state.
 * Long-lived refresh credentials are never stored in localStorage/sessionStorage;
 * they reside exclusively in an HttpOnly SameSite=Lax cookie managed by the backend.
 */
export const useAuthStore = create<AuthState>((set) => ({
  accessToken: null,
  user: null,
  isBootstrapping: true,
  setSession: (accessToken, user) =>
    set({ accessToken, user, isBootstrapping: false }),
  setUser: (user) => set({ user }),
  clearSession: () =>
    set({ accessToken: null, user: null, isBootstrapping: false }),
  setBootstrapping: (isBootstrapping) => set({ isBootstrapping }),
}));

