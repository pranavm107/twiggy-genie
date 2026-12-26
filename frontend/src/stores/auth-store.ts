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
  sessionGeneration: number;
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
  sessionGeneration: 0,
  setSession: (accessToken, user) =>
    set((state) => ({
      accessToken,
      user,
      isBootstrapping: false,
      sessionGeneration: state.sessionGeneration + 1,
    })),
  setUser: (user) => set({ user }),
  clearSession: () =>
    set((state) => ({
      accessToken: null,
      user: null,
      isBootstrapping: false,
      sessionGeneration: state.sessionGeneration + 1,
    })),
  setBootstrapping: (isBootstrapping) => set({ isBootstrapping }),
}));

