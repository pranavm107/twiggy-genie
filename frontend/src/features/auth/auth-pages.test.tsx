import "@testing-library/jest-dom/vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it } from "vitest";
import { ProtectedRoute } from "@/components/auth/protected-route";
import { LoginPage } from "@/features/auth/login-page";
import { SignupPage } from "@/features/auth/signup-page";
import { useAuthStore } from "@/stores/auth-store";

describe("Auth pages and ProtectedRoute", () => {
  it("renders login and signup forms", () => {
    render(
      <MemoryRouter initialEntries={["/login"]}>
        <Routes>
          <Route path="/login" element={<LoginPage />} />
          <Route path="/signup" element={<SignupPage />} />
        </Routes>
      </MemoryRouter>
    );
    expect(screen.getByText(/Sign in to Twiggy Genie/i)).toBeInTheDocument();

    render(
      <MemoryRouter initialEntries={["/signup"]}>
        <Routes>
          <Route path="/signup" element={<SignupPage />} />
        </Routes>
      </MemoryRouter>
    );
    expect(screen.getByText(/Create your account/i)).toBeInTheDocument();
  });

  it("redirects unauthenticated users from ProtectedRoute to /login", () => {
    useAuthStore.getState().clearSession();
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
    expect(screen.getByText("Login Screen")).toBeInTheDocument();
  });
});

