import { createBrowserRouter } from "react-router-dom";
import { ProtectedRoute } from "@/components/auth/protected-route";
import { LoginPage } from "@/features/auth/login-page";
import { SignupPage } from "@/features/auth/signup-page";
import { GeniePage } from "@/features/genie/genie-page";
import { HomePage } from "@/features/home/home-page";
import { ProfilePage } from "@/features/profile/profile-page";

export const router = createBrowserRouter([
  {
    path: "/",
    element: <HomePage />,
  },
  {
    path: "/login",
    element: <LoginPage />,
  },
  {
    path: "/signup",
    element: <SignupPage />,
  },
  {
    path: "/profile",
    element: (
      <ProtectedRoute>
        <ProfilePage />
      </ProtectedRoute>
    ),
  },
  {
    path: "/genie",
    element: (
      <ProtectedRoute>
        <GeniePage />
      </ProtectedRoute>
    ),
  },
]);
