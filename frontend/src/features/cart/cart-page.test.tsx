import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ToastProvider } from "@/components/ui/toast";
import { CartPage } from "@/features/cart/cart-page";
import { formatInrFromPaise } from "@/lib/utils";
import { cartService } from "@/services/cart-service";
import { useAuthStore } from "@/stores/auth-store";

function renderCartPage() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <ToastProvider>
        <MemoryRouter>
          <CartPage />
        </MemoryRouter>
      </ToastProvider>
    </QueryClientProvider>
  );
}

describe("CartPage & OrderPreview financial formatting", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    useAuthStore.getState().setSession("tok-test", {
      id: "u1",
      email: "test@example.com",
      display_name: "Test User",
      status: "active",
      created_at: "2026-01-01T00:00:00Z",
      last_login_at: null,
    });
  });

  it("rejects undefined, null, NaN, and Infinity without falling back to zero", () => {
    expect(formatInrFromPaise(24900)).toBe("₹249.00");
    expect(formatInrFromPaise(0)).toBe("₹0.00");
    expect(formatInrFromPaise(undefined)).toBe("Price unavailable");
    expect(formatInrFromPaise(null)).toBe("Price unavailable");
    expect(formatInrFromPaise(Number.NaN)).toBe("Price unavailable");
    expect(formatInrFromPaise(Number.POSITIVE_INFINITY)).toBe("Price unavailable");
  });

  it("renders backend current_unit_price_paise, line_total_paise, subtotal_paise, and zero charges without ₹NaN", async () => {
    vi.spyOn(cartService, "getCart").mockResolvedValue({
      id: "cart-1",
      status: "active",
      cart_version: 1,
      restaurant_name: "Phase11 Spice Garden [TEST]",
      restaurant: null,
      items: [
        {
          id: "item-1",
          dish_id: "P11D01",
          dish_name: "P11 Jain Masala Dosa [TEST]",
          quantity: 1,
          current_unit_price_paise: 24900,
          unit_price_paise_snapshot: 24900,
          line_total_paise: 24900,
          availability_status: "available",
          allergen_metadata_status: "verified_complete",
        },
      ],
      subtotal_paise: 24900,
    });

    vi.spyOn(cartService, "generatePreview").mockResolvedValue({
      preview_id: "prev-1",
      cart_id: "cart-1",
      cart_version: 1,
      restaurant: {
        id: "P11R01",
        name: "Phase11 Spice Garden [TEST]",
        city: "Bengaluru",
        cuisine: "South Indian",
        description: "Test restaurant",
        lat: "12.971600",
        lng: "77.594600",
        rating: "4.6",
        open_hours: "09:00-23:00",
        operating_status: "open",
        price_band: 2,
      },
      items: [
        {
          id: "item-1",
          dish_id: "P11D01",
          dish_name: "P11 Jain Masala Dosa [TEST]",
          quantity: 1,
          current_unit_price_paise: 24900,
          unit_price_paise_snapshot: 24900,
          line_total_paise: 24900,
          availability_status: "available",
          allergen_metadata_status: "verified_complete",
        },
      ],
      subtotal_paise: 24900,
      charges: [
        {
          code: "delivery_fee",
          label: "Delivery fee",
          amount_paise: 0,
          rule_status: "not_defined",
          note: "0 paise applied.",
        },
        {
          code: "taxes",
          label: "Taxes",
          amount_paise: 0,
          rule_status: "not_defined",
          note: "0 paise applied.",
        },
      ],
      estimated_total_paise: 24900,
      expires_at: "2026-12-25T16:00:00Z",
    });

    vi.spyOn(cartService, "createTransactionAuthorization").mockResolvedValue({
      authorization_id: "auth-1",
      cart_id: "cart-1",
      cart_version: 1,
      profile_version: 1,
      delivery_city: "Bengaluru",
      address_snapshot: "100 Test Road, Bengaluru",
      amount_paise: 24900,
      currency: "INR",
      authorization_status: "pending_primary",
      requires_secondary_confirmation: false,
      expires_at: "2026-12-25T16:00:00Z",
    });

    renderCartPage();

    await waitFor(() => {
      expect(screen.getByText(/₹249\.00 each/)).toBeInTheDocument();
    });
    expect(document.body.textContent).not.toContain("₹NaN");

    fireEvent.click(screen.getByRole("button", { name: /Generate Order Preview/i }));

    await waitFor(() => {
      expect(screen.getByText("Authoritative Total")).toBeInTheDocument();
    });
    expect(screen.getByText("₹0.00")).toBeInTheDocument();
    expect(document.body.textContent).not.toContain("₹NaN");
  });

  it("updates displayed line total and subtotal when quantity changes", async () => {
    const getCartSpy = vi
      .spyOn(cartService, "getCart")
      .mockResolvedValueOnce({
        id: "cart-1",
        status: "active",
        cart_version: 1,
        restaurant_name: "Phase11 Spice Garden [TEST]",
        restaurant: null,
        items: [
          {
            id: "item-1",
            dish_id: "P11D01",
            dish_name: "P11 Jain Masala Dosa [TEST]",
            quantity: 1,
            current_unit_price_paise: 24900,
            line_total_paise: 24900,
            availability_status: "available",
            allergen_metadata_status: "verified_complete",
          },
        ],
        subtotal_paise: 24900,
      })
      .mockResolvedValueOnce({
        id: "cart-1",
        status: "active",
        cart_version: 2,
        restaurant_name: "Phase11 Spice Garden [TEST]",
        restaurant: null,
        items: [
          {
            id: "item-1",
            dish_id: "P11D01",
            dish_name: "P11 Jain Masala Dosa [TEST]",
            quantity: 2,
            current_unit_price_paise: 24900,
            line_total_paise: 49800,
            availability_status: "available",
            allergen_metadata_status: "verified_complete",
          },
        ],
        subtotal_paise: 49800,
      });

    const updateSpy = vi.spyOn(cartService, "updateItem").mockResolvedValue({
      id: "cart-1",
      status: "active",
      cart_version: 2,
      restaurant_name: "Phase11 Spice Garden [TEST]",
      restaurant: null,
      items: [],
      subtotal_paise: 49800,
    });

    renderCartPage();

    await waitFor(() => {
      expect(screen.getByText(/₹249\.00 each/)).toBeInTheDocument();
    });

    fireEvent.click(
      screen.getByRole("button", { name: /Increase P11 Jain Masala Dosa/i })
    );

    await waitFor(() => {
      expect(updateSpy).toHaveBeenCalledWith("item-1", 2, 1);
      expect(getCartSpy).toHaveBeenCalledTimes(2);
      expect(screen.getAllByText("₹498.00").length).toBeGreaterThanOrEqual(2);
    });
  });

  it("renders 'Price unavailable' instead of ₹NaN or ₹0.00 for missing or invalid monetary values", async () => {
    vi.spyOn(cartService, "getCart").mockResolvedValue({
      id: "cart-1",
      status: "active",
      cart_version: 1,
      restaurant_name: "Phase11 Spice Garden [TEST]",
      restaurant: null,
      items: [
        {
          id: "item-1",
          dish_id: "P11D01",
          dish_name: "Broken Price Dish",
          quantity: 1,
          line_total_paise: Number.NaN,
          availability_status: "available",
          allergen_metadata_status: "verified_complete",
        },
      ],
      subtotal_paise: 10000,
    });

    renderCartPage();

    await waitFor(() => {
      expect(screen.getByText(/Price unavailable each/)).toBeInTheDocument();
    });
    expect(document.body.textContent).not.toContain("₹NaN");
  });
});

