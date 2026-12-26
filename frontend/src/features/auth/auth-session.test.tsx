import "@testing-library/jest-dom/vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ProtectedRoute } from "@/components/auth/protected-route";
import { apiRequest, cancelInFlightRefresh, refreshAccessToken } from "@/services/api-client";
import { loginUser, logoutUser } from "@/services/auth-service";
import { useAuthStore, type AuthUser } from "@/stores/auth-store";

const MOCK_USER: AuthUser = {
  id: "user-1",
  email: "aarav@example.com",
  display_name: "Aarav",
  status: "active",
  created_at: "2026-01-01T00:00:00Z",
  last_login_at: "2026-01-01T00:00:00Z",
};

function makeJsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

describe("Authentication session lifecycle and race-condition guards", () => {
  beforeEach(() => {
    cancelInFlightRefresh();
    useAuthStore.getState().clearSession();
    vi.restoreAllMocks();
  });

  afterEach(() => {
    cancelInFlightRefresh();
    vi.unstubAllGlobals();
  });

  it("handles normal login and token refresh", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/login")) {
        return makeJsonResponse({
          access_token: "token-initial",
          token_type: "bearer",
          expires_in: 900,
          user: MOCK_USER,
        });
      }
      if (url.endsWith("/api/v1/auth/refresh")) {
        return makeJsonResponse({
          access_token: "token-refreshed",
          token_type: "bearer",
          expires_in: 900,
          user: MOCK_USER,
        });
      }
      return makeJsonResponse({ detail: "Not found" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    await loginUser({ email: "aarav@example.com", password: "StrongPassword1" });
    expect(useAuthStore.getState().accessToken).toBe("token-initial");
    expect(useAuthStore.getState().user?.email).toBe("aarav@example.com");

    const refreshed = await refreshAccessToken();
    expect(refreshed).toBe("token-refreshed");
    expect(useAuthStore.getState().accessToken).toBe("token-refreshed");
  });

  it("handles normal logout and clears session after backend revocation", async () => {
    useAuthStore.getState().setSession("token-active", MOCK_USER);

    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/logout")) {
        return makeJsonResponse({ message: "Logged out successfully." });
      }
      return makeJsonResponse({}, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    await logoutUser();

    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining("/api/v1/auth/logout"),
      expect.objectContaining({ method: "POST", credentials: "include" })
    );
    expect(useAuthStore.getState().accessToken).toBeNull();
    expect(useAuthStore.getState().user).toBeNull();
  });

  it("aborts in-flight refresh when logout is triggered while refresh is pending", async () => {
    useAuthStore.getState().setSession("token-active", MOCK_USER);

    let capturedSignal: AbortSignal | undefined;
    const refreshDeferred = deferred<Response>();

    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/refresh")) {
        capturedSignal = init?.signal ?? undefined;
        init?.signal?.addEventListener("abort", () => {
          refreshDeferred.reject(new DOMException("Aborted", "AbortError"));
        });
        return refreshDeferred.promise;
      }
      if (url.endsWith("/api/v1/auth/logout")) {
        return Promise.resolve(makeJsonResponse({ message: "Logged out successfully." }));
      }
      return Promise.resolve(makeJsonResponse({}, 404));
    });
    vi.stubGlobal("fetch", fetchMock);

    const pendingRefresh = refreshAccessToken();
    await logoutUser();
    const result = await pendingRefresh;

    expect(capturedSignal?.aborted).toBe(true);
    expect(result).toBeNull();
    expect(useAuthStore.getState().accessToken).toBeNull();
    expect(useAuthStore.getState().user).toBeNull();
  });

  it("prevents a delayed 200 refresh response arriving after logout from restoring the session", async () => {
    useAuthStore.getState().setSession("token-active", MOCK_USER);

    // Simulate a fetch mock that ignores AbortSignal and resolves 200 AFTER logout completes
    const refreshDeferred = deferred<Response>();
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/refresh")) {
        return refreshDeferred.promise;
      }
      if (url.endsWith("/api/v1/auth/logout")) {
        return Promise.resolve(makeJsonResponse({ message: "Logged out successfully." }));
      }
      return Promise.resolve(makeJsonResponse({}, 404));
    });
    vi.stubGlobal("fetch", fetchMock);

    const pendingRefresh = refreshAccessToken();
    await logoutUser();

    // Now the delayed refresh response arrives with a valid 200 token payload
    refreshDeferred.resolve(
      makeJsonResponse({
        access_token: "stale-zombie-token",
        token_type: "bearer",
        expires_in: 900,
        user: MOCK_USER,
      })
    );

    const result = await pendingRefresh;
    expect(result).toBeNull();
    expect(useAuthStore.getState().accessToken).toBeNull();
    expect(useAuthStore.getState().user).toBeNull();
  });

  it("coordinates concurrent refresh requests into a single network call", async () => {
    const refreshDeferred = deferred<Response>();
    const fetchMock = vi.fn(() => refreshDeferred.promise);
    vi.stubGlobal("fetch", fetchMock);

    const p1 = refreshAccessToken();
    const p2 = refreshAccessToken();
    const p3 = refreshAccessToken();

    expect(fetchMock).toHaveBeenCalledTimes(1);

    refreshDeferred.resolve(
      makeJsonResponse({
        access_token: "shared-new-token",
        token_type: "bearer",
        expires_in: 900,
        user: MOCK_USER,
      })
    );

    const [t1, t2, t3] = await Promise.all([p1, p2, p3]);
    expect(t1).toBe("shared-new-token");
    expect(t2).toBe("shared-new-token");
    expect(t3).toBe("shared-new-token");
    expect(useAuthStore.getState().accessToken).toBe("shared-new-token");
  });

  it("leaves user unauthenticated on refresh network failure", async () => {
    useAuthStore.getState().setSession("token-active", MOCK_USER);
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        throw new Error("Network failure");
      })
    );

    const result = await refreshAccessToken();
    expect(result).toBeNull();
    expect(useAuthStore.getState().accessToken).toBeNull();
    expect(useAuthStore.getState().user).toBeNull();
  });

  it("clears session when refresh token is expired (401)", async () => {
    useAuthStore.getState().setSession("token-expired", MOCK_USER);
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith("/api/v1/protected")) {
          return makeJsonResponse({ detail: "Unauthorized" }, 401);
        }
        if (url.endsWith("/api/v1/auth/refresh")) {
          return makeJsonResponse({ detail: "Invalid or expired refresh token." }, 401);
        }
        return makeJsonResponse({}, 404);
      })
    );

    await expect(apiRequest("/api/v1/protected")).rejects.toThrow();
    expect(useAuthStore.getState().accessToken).toBeNull();
    expect(useAuthStore.getState().user).toBeNull();
  });

  it("supports clean re-login after logout without interference from earlier refresh", async () => {
    useAuthStore.getState().setSession("token-1", MOCK_USER);

    const oldRefreshDeferred = deferred<Response>();
    let refreshCount = 0;

    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith("/api/v1/auth/refresh")) {
          refreshCount += 1;
          if (refreshCount === 1) {
            return oldRefreshDeferred.promise;
          }
          return Promise.resolve(
            makeJsonResponse({
              access_token: "token-2-refreshed",
              token_type: "bearer",
              expires_in: 900,
              user: MOCK_USER,
            })
          );
        }
        if (url.endsWith("/api/v1/auth/logout")) {
          return Promise.resolve(makeJsonResponse({ message: "Logged out successfully." }));
        }
        if (url.endsWith("/api/v1/auth/login")) {
          return Promise.resolve(
            makeJsonResponse({
              access_token: "token-2",
              token_type: "bearer",
              expires_in: 900,
              user: MOCK_USER,
            })
          );
        }
        return Promise.resolve(makeJsonResponse({}, 404));
      })
    );

    const staleRefresh = refreshAccessToken();
    await logoutUser();
    await loginUser({ email: "aarav@example.com", password: "StrongPassword1" });
    expect(useAuthStore.getState().accessToken).toBe("token-2");

    // Old refresh settles late with a stale token; must NOT overwrite token-2
    oldRefreshDeferred.resolve(
      makeJsonResponse({
        access_token: "stale-token-1",
        token_type: "bearer",
        expires_in: 900,
        user: MOCK_USER,
      })
    );
    expect(await staleRefresh).toBeNull();
    expect(useAuthStore.getState().accessToken).toBe("token-2");

    // New refresh works cleanly
    expect(await refreshAccessToken()).toBe("token-2-refreshed");
    expect(useAuthStore.getState().accessToken).toBe("token-2-refreshed");
  });

  it("blocks protected route access after logout even if a delayed refresh resolves", async () => {
    useAuthStore.getState().setSession("token-active", MOCK_USER);

    const refreshDeferred = deferred<Response>();
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith("/api/v1/auth/refresh")) {
          return refreshDeferred.promise;
        }
        if (url.endsWith("/api/v1/auth/logout")) {
          return Promise.resolve(makeJsonResponse({ message: "Logged out successfully." }));
        }
        return Promise.resolve(makeJsonResponse({}, 404));
      })
    );

    const pendingRefresh = refreshAccessToken();
    await logoutUser();

    refreshDeferred.resolve(
      makeJsonResponse({
        access_token: "zombie-token",
        token_type: "bearer",
        expires_in: 900,
        user: MOCK_USER,
      })
    );
    await pendingRefresh;

    render(
      <MemoryRouter initialEntries={["/profile"]}>
        <Routes>
          <Route path="/login" element={<div>Login Screen</div>} />
          <Route
            path="/profile"
            element={
              <ProtectedRoute>
                <div>Protected Profile</div>
              </ProtectedRoute>
            }
          />
        </Routes>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText("Login Screen")).toBeInTheDocument();
    });
    expect(screen.queryByText("Protected Profile")).not.toBeInTheDocument();
  });
});

