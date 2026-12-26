import { useAuthStore, type AuthUser } from "@/stores/auth-store";

const rawApiBaseUrl = import.meta.env.VITE_API_BASE_URL?.trim();

if (
  import.meta.env.PROD &&
  (!rawApiBaseUrl || rawApiBaseUrl.includes("localhost"))
) {
  throw new Error(
    "VITE_API_BASE_URL must be configured to the production HTTPS API origin."
  );
}

export const API_BASE_URL = rawApiBaseUrl || "http://localhost:8000";

export class ApiError extends Error {
  status: number;
  code?: string;
  constructor(status: number, message: string, code?: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

interface AuthTokenPayload {
  access_token: string;
  user: AuthUser;
}

let refreshPromise: Promise<string | null> | null = null;
let refreshAbortController: AbortController | null = null;

/**
 * Cancel any in-flight refresh request and clear the shared refresh promise
 * so a pending refresh cannot outlive a logout or session invalidation.
 */
export function cancelInFlightRefresh(): void {
  if (refreshAbortController) {
    refreshAbortController.abort();
    refreshAbortController = null;
  }
  refreshPromise = null;
}

export async function refreshAccessToken(): Promise<string | null> {
  if (refreshPromise) {
    return refreshPromise;
  }
  const startGeneration = useAuthStore.getState().sessionGeneration;
  const controller = new AbortController();
  refreshAbortController = controller;

  refreshPromise = (async () => {
    try {
      const response = await fetch(`${API_BASE_URL}/api/v1/auth/refresh`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        signal: controller.signal,
      });
      if (useAuthStore.getState().sessionGeneration !== startGeneration) {
        return null;
      }
      if (!response.ok) {
        useAuthStore.getState().clearSession();
        return null;
      }
      const data = (await response.json()) as AuthTokenPayload;
      if (useAuthStore.getState().sessionGeneration !== startGeneration) {
        return null;
      }
      useAuthStore.getState().setSession(data.access_token, data.user);
      return data.access_token;
    } catch {
      if (useAuthStore.getState().sessionGeneration === startGeneration) {
        useAuthStore.getState().clearSession();
      }
      return null;
    } finally {
      if (refreshAbortController === controller) {
        refreshPromise = null;
        refreshAbortController = null;
      }
    }
  })();

  return refreshPromise;
}

export async function apiRequest<T>(
  path: string,
  options: RequestInit = {},
  retryOnUnauthorized = true
): Promise<T> {
  const { accessToken } = useAuthStore.getState();
  const headers = new Headers(options.headers);
  if (!headers.has("Content-Type") && options.body) {
    headers.set("Content-Type", "application/json");
  }
  if (accessToken) {
    headers.set("Authorization", `Bearer ${accessToken}`);
  }

  const response = await fetch(`${API_BASE_URL}${path}`, {
    ...options,
    headers,
    credentials: "include",
  });

  if (response.status === 401 && retryOnUnauthorized) {
    const newToken = await refreshAccessToken();
    if (newToken && useAuthStore.getState().accessToken) {
      return apiRequest<T>(path, options, false);
    }
  }

  if (!response.ok) {
    let message = "Request failed.";
    let code: string | undefined;
    try {
      const body = (await response.json()) as { detail?: unknown };
      if (typeof body.detail === "string") {
        message = body.detail;
      } else if (
        typeof body.detail === "object" &&
        body.detail !== null &&
        !Array.isArray(body.detail)
      ) {
        const detailObj = body.detail as { message?: unknown; code?: unknown };
        if (typeof detailObj.message === "string" && detailObj.message) {
          message = detailObj.message;
        }
        if (typeof detailObj.code === "string" && detailObj.code) {
          code = detailObj.code;
        }
      } else if (Array.isArray(body.detail) && body.detail[0]?.msg) {
        message = String(body.detail[0].msg);
      }
    } catch {
      // Keep generic fallback message
    }
    throw new ApiError(response.status, message, code);
  }

  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}

