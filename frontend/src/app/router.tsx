import { createBrowserRouter } from "react-router-dom";
import { ProtectedRoute } from "@/components/auth/protected-route";
import { LoginPage } from "@/features/auth/login-page";
import { SignupPage } from "@/features/auth/signup-page";
import { CartPage } from "@/features/cart/cart-page";
import { DiscoverPage } from "@/features/discovery/discover-page";
import { RestaurantDetailPage } from "@/features/discovery/restaurant-detail-page";
import { GeniePage } from "@/features/genie/genie-page";
import { HomePage } from "@/features/home/home-page";
import { OrderDetailPage } from "@/features/orders/order-detail-page";
import { OrdersPage } from "@/features/orders/orders-page";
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
    path: "/register",
    element: <SignupPage />,
  },
  {
    path: "/discover",
    element: (
      <ProtectedRoute>
        <DiscoverPage />
      </ProtectedRoute>
    ),
  },
  {
    path: "/restaurants",
    element: (
      <ProtectedRoute>
        <DiscoverPage />
      </ProtectedRoute>
    ),
  },
  {
    path: "/restaurants/:restaurantId",
    element: (
      <ProtectedRoute>
        <RestaurantDetailPage />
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
  {
    path: "/cart",
    element: (
      <ProtectedRoute>
        <CartPage />
      </ProtectedRoute>
    ),
  },
  {
    path: "/orders",
    element: (
      <ProtectedRoute>
        <OrdersPage />
      </ProtectedRoute>
    ),
  },
  {
    path: "/orders/:orderId",
    element: (
      <ProtectedRoute>
        <OrderDetailPage />
      </ProtectedRoute>
    ),
  },
  {
    path: "/profile",
    element: (
      <ProtectedRoute>
        <ProfilePage />
      </ProtectedRoute>
    ),
  },
]);
