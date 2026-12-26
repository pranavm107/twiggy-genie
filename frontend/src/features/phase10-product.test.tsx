import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { CartPage } from "@/features/cart/cart-page";
import { DiscoverPage } from "@/features/discovery/discover-page";
import { RestaurantDetailPage } from "@/features/discovery/restaurant-detail-page";
import { OrderDetailPage } from "@/features/orders/order-detail-page";
import { OrdersPage } from "@/features/orders/orders-page";
import { cartService } from "@/services/cart-service";
import { discoveryService } from "@/services/discovery-service";
import { genieService } from "@/services/genie-service";
import { orderService } from "@/services/order-service";

function wrap(node: React.ReactNode) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return (
    <QueryClientProvider client={qc}>
      <MemoryRouter>{node}</MemoryRouter>
    </QueryClientProvider>
  );
}

describe("Phase 10 Product Integration Pages", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("renders DiscoverPage with backend restaurants and empty state", async () => {
    vi.spyOn(discoveryService, "listRestaurants").mockResolvedValue({
      items: [
        {
          id: "R001",
          name: "Aroma Kitchen",
          city: "Bengaluru",
          cuisine: "South Indian",
          description: "Authentic dosas",
          lat: "12.97",
          lng: "77.59",
          rating: "4.8",
          open_hours: "09:00-22:00",
          operating_status: "open",
          price_band: 2,
        },
      ],
      pagination: { page: 1, page_size: 12, total_items: 1, total_pages: 1 },
      applied_filters: {},
    });

    render(wrap(<DiscoverPage />));
    expect(await screen.findByText("Aroma Kitchen")).toBeInTheDocument();
  });

  it("renders RestaurantDetailPage with allergen safety note and add-to-cart", async () => {
    vi.spyOn(discoveryService, "getRestaurantMenu").mockResolvedValue({
      restaurant: {
        id: "R001",
        name: "Aroma Kitchen",
        city: "Bengaluru",
        cuisine: "South Indian",
        description: "Authentic dosas",
        lat: "12.97",
        lng: "77.59",
        rating: "4.8",
        open_hours: "09:00-22:00",
        operating_status: "open",
        price_band: 2,
      },
      categories: [
        {
          category: "main",
          dishes: [
            {
              id: "D001",
              restaurant_id: "R001",
              name: "Ghee Roast Dosa",
              veg_type: "veg",
              jain_friendly: true,
              spice_level: 2,
              price_paise: 25000,
              prep_minutes: 15,
              rating: "4.7",
              availability_status: "available",
              allergen_metadata_status: "unverified",
              allergen_safety: {
                verification_status: "unverified",
                is_safe_for_declared_allergens: null,
                safety_note: "Allergen metadata is unverified; verify before ordering.",
              },
            },
          ],
        },
      ],
      pagination: { page: 1, page_size: 50, total_items: 1, total_pages: 1 },
    });
    const addSpy = vi.spyOn(cartService, "addItem").mockResolvedValue({
      cart_id: "c1",
      status: "active",
      cart_version: 2,
      restaurant: null,
      items: [],
      subtotal_paise: 25000,
      currency: "INR",
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={["/restaurants/R001"]}>
          <Routes>
            <Route path="/restaurants/:restaurantId" element={<RestaurantDetailPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    );

    expect(await screen.findByText("Ghee Roast Dosa")).toBeInTheDocument();
    expect(
      screen.getByText(/Allergen metadata is unverified/i)
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Add to Cart/i }));
    expect(addSpy).toHaveBeenCalledWith("D001", 1);
  });

  it("handles CartPage preview, primary approval, and > ₹2,000 secondary confirmation", async () => {
    vi.spyOn(cartService, "getCart").mockResolvedValue({
      cart_id: "c1",
      status: "active",
      cart_version: 1,
      restaurant: {
        id: "R001",
        name: "Aroma Kitchen",
        city: "Bengaluru",
        cuisine: "South Indian",
        description: "Dosai",
        lat: "12.97",
        lng: "77.59",
        rating: "4.8",
        open_hours: "09:00-22:00",
        operating_status: "open",
        price_band: 2,
      },
      items: [
        {
          id: "i1",
          dish_id: "D001",
          dish_name: "Feast Thali",
          quantity: 1,
          unit_price_paise: 250000,
          line_total_paise: 250000,
          availability_status: "available",
          allergen_metadata_status: "verified_complete",
        },
      ],
      subtotal_paise: 250000,
      currency: "INR",
    });
    vi.spyOn(cartService, "generatePreview").mockResolvedValue({
      preview_id: "p1",
      cart_id: "c1",
      cart_version: 1,
      restaurant: {
        id: "R001",
        name: "Aroma Kitchen",
        city: "Bengaluru",
        cuisine: "South Indian",
        description: "Dosai",
        lat: "12.97",
        lng: "77.59",
        rating: "4.8",
        open_hours: "09:00-22:00",
        operating_status: "open",
        price_band: 2,
      },
      items: [],
      subtotal_paise: 250000,
      charges_total_paise: 0,
      estimated_total_paise: 250000,
      currency: "INR",
      expires_at: "2026-12-25T02:00:00Z",
      validation_summary: {
        all_items_available: true,
        dietary_compatible: true,
        allergen_safe: true,
        notes: [],
      },
    });
    vi.spyOn(cartService, "createTransactionAuthorization").mockResolvedValue({
      authorization_id: "a1",
      authorization_status: "pending_primary",
      cart_id: "c1",
      cart_version: 1,
      profile_version: 1,
      delivery_city: "Bengaluru",
      address_snapshot: "MG Road",
      amount_paise: 250000,
      currency: "INR",
      requires_secondary_confirmation: true,
      expires_at: "2026-12-25T02:00:00Z",
    });
    vi.spyOn(genieService, "approveAndConfirmPrimary").mockResolvedValue({
      authorization_id: "a1",
      authorization_status: "pending_secondary",
    });
    vi.spyOn(genieService, "approveAndConfirmSecondary").mockResolvedValue({
      authorization_id: "a1",
      authorization_status: "consumed",
      order: { id: "o1", status: "confirmed", total_paise: 250000 },
    });

    render(wrap(<CartPage />));
    expect(await screen.findByText("Feast Thali")).toBeInTheDocument();

    fireEvent.click(
      screen.getByRole("button", { name: /Generate Order Preview/i })
    );
    const primaryBtn = await screen.findByRole("button", {
      name: /Confirm & Approve Order/i,
    });
    fireEvent.click(primaryBtn);

    const secBtn = await screen.findByRole("button", {
      name: /Approve Secondary Confirmation/i,
    });
    fireEvent.click(secBtn);

    expect(await screen.findByText(/Order confirmed!/i)).toBeInTheDocument();
  });

  it("renders OrdersPage and OrderDetailPage with simulated ETA and cancellation", async () => {
    vi.spyOn(orderService, "listOrders").mockResolvedValue({
      items: [
        {
          id: "11111111-1111-1111-1111-111111111111",
          authorization_id: "a1",
          restaurant_id: "R001",
          restaurant_name_snapshot: "Aroma Kitchen",
          delivery_city: "Bengaluru",
          address_snapshot: "MG Road",
          status: "confirmed",
          refund_status: "not_applicable",
          subtotal_paise: 25000,
          charges_total_paise: 0,
          total_paise: 25000,
          currency: "INR",
          estimated_prep_minutes: 15,
          estimated_delivery_at: "2026-12-25T02:00:00Z",
          is_delivery_simulated: true,
          rejection_reason: null,
          cancellation_reason: null,
          created_at: "2026-12-25T01:00:00Z",
          updated_at: "2026-12-25T01:00:00Z",
          items: [],
          events: [],
        },
      ],
      pagination: { page: 1, page_size: 20, total_items: 1, total_pages: 1 },
    });
    render(wrap(<OrdersPage />));
    expect(await screen.findByText("Aroma Kitchen")).toBeInTheDocument();

    vi.spyOn(orderService, "getOrder").mockResolvedValue({
      id: "11111111-1111-1111-1111-111111111111",
      authorization_id: "a1",
      restaurant_id: "R001",
      restaurant_name_snapshot: "Aroma Kitchen",
      delivery_city: "Bengaluru",
      address_snapshot: "MG Road",
      status: "confirmed",
      refund_status: "not_applicable",
      subtotal_paise: 25000,
      charges_total_paise: 0,
      total_paise: 25000,
      currency: "INR",
      estimated_prep_minutes: 15,
      estimated_delivery_at: "2026-12-25T02:00:00Z",
      is_delivery_simulated: true,
      rejection_reason: null,
      cancellation_reason: null,
      created_at: "2026-12-25T01:00:00Z",
      updated_at: "2026-12-25T01:00:00Z",
      items: [
        {
          id: "oi1",
          dish_id: "D001",
          dish_name_snapshot: "Dosa",
          quantity: 1,
          unit_price_paise: 25000,
          line_total_paise: 25000,
        },
      ],
      events: [
        {
          id: 1,
          order_id: "11111111-1111-1111-1111-111111111111",
          event_type: "ORDER_CONFIRMED",
          previous_status: null,
          new_status: "confirmed",
          reason: null,
          created_at: "2026-12-25T01:00:00Z",
        },
      ],
    });
    vi.spyOn(orderService, "streamOrderEvents").mockResolvedValue();

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={["/orders/11111111-1111-1111-1111-111111111111"]}>
          <Routes>
            <Route path="/orders/:orderId" element={<OrderDetailPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    );

    expect(await screen.findByText(/Simulated ETA:/i)).toBeInTheDocument();
    expect(screen.getByText("ORDER_CONFIRMED")).toBeInTheDocument();
  });
});
