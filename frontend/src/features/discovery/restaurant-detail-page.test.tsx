import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { RestaurantDetailPage } from "@/features/discovery/restaurant-detail-page";
import { cartService } from "@/services/cart-service";
import {
  discoveryService,
  type DishSummary,
  type RestaurantMenuResponse,
  type RestaurantSummary,
} from "@/services/discovery-service";

const BASE_RESTAURANT: RestaurantSummary = {
  id: "R001",
  name: "Chaat Hub 1",
  city: "Bengaluru",
  cuisine: "South Indian",
  description: "South Indian favourites in Bengaluru, cooked fresh.",
  lat: "13.04221",
  lng: "77.61355",
  rating: "4.7",
  open_hours: "10:00-23:00",
  operating_status: "open",
  price_band: 2,
};

function makeDish(overrides: Partial<DishSummary> = {}): DishSummary {
  return {
    id: "D0001",
    restaurant_id: "R001",
    name: "Idli Sambar (Combo)",
    category: "unknown",
    veg_type: "veg",
    jain_friendly: true,
    spice_level: 2,
    price_paise: 34300,
    prep_minutes: 25,
    rating: "4.5",
    availability_status: "available",
    allergens: [],
    allergen_safety: {
      status: "partial",
      is_safe_for_restrictions: null,
      note: "Allergen metadata is partial or unverified; verify before ordering.",
    },
    ...overrides,
  };
}

function renderMenuPage() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={["/restaurants/R001"]}>
        <Routes>
          <Route path="/restaurants/:restaurantId" element={<RestaurantDetailPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>
  );
}

describe("RestaurantDetailPage menu metadata clarity", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("renders valid categories and falls back to 'Category unavailable' for unknown/null/missing without using cuisine", async () => {
    const response: RestaurantMenuResponse = {
      restaurant: BASE_RESTAURANT,
      categories: [
        {
          category: "starters",
          dishes: [makeDish({ id: "D1", name: "Medu Vada", category: "starters" })],
        },
        {
          category: "unknown",
          dishes: [makeDish({ id: "D2", name: "Idli Sambar" })],
        },
        {
          category: null,
          dishes: [makeDish({ id: "D3", name: "Rava Upma" })],
        },
        {
          category: "",
          dishes: [makeDish({ id: "D4", name: "Pongal" })],
        },
        {
          category: "desserts",
          dishes: [],
        },
      ],
      pagination: { page: 1, page_size: 50, total_items: 4, total_pages: 1 },
    };

    vi.spyOn(discoveryService, "getRestaurantMenu").mockResolvedValue(response);

    renderMenuPage();

    expect(await screen.findByText("Medu Vada")).toBeInTheDocument();

    const headings = screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent);
    expect(headings).toEqual(["starters", "Category unavailable"]);
    expect(screen.queryByRole("heading", { level: 2, name: /^unknown$/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { level: 2, name: /desserts/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { level: 2, name: /South Indian/i })).not.toBeInTheDocument();
  });

  it("merges duplicate category groups without rendering duplicate headings", async () => {
    const response: RestaurantMenuResponse = {
      restaurant: BASE_RESTAURANT,
      categories: [
        {
          category: "starters",
          dishes: [makeDish({ id: "D1", name: "Medu Vada", category: "starters" })],
        },
        {
          category: "Starters",
          dishes: [makeDish({ id: "D2", name: "Masala Papad", category: "Starters" })],
        },
      ],
      pagination: { page: 1, page_size: 50, total_items: 2, total_pages: 1 },
    };

    vi.spyOn(discoveryService, "getRestaurantMenu").mockResolvedValue(response);

    renderMenuPage();

    expect(await screen.findByText("Medu Vada")).toBeInTheDocument();
    expect(screen.getByText("Masala Papad")).toBeInTheDocument();
    expect(screen.getAllByRole("heading", { level: 2 })).toHaveLength(1);
  });

  it("renders distinct verified, partial, unverified, and fallback allergen metadata messages without empty banners or allergen-free claims", async () => {
    const invalidDish = {
      ...makeDish({ id: "D5", name: "Mystery Curry" }),
      allergen_safety: {
        status: "bogus_status",
        is_safe_for_restrictions: null,
        note: "",
      },
    } as unknown as DishSummary;

    const missingSafetyDish = {
      ...makeDish({ id: "D6", name: "Plain Dosa" }),
      allergen_safety: undefined,
    } as unknown as DishSummary;

    const response: RestaurantMenuResponse = {
      restaurant: BASE_RESTAURANT,
      categories: [
        {
          category: "unknown",
          dishes: [
            makeDish({
              id: "D1",
              name: "Verified Dish",
              allergens: [],
              allergen_safety: {
                status: "verified_complete",
                is_safe_for_restrictions: null,
                note: "Verified complete allergen profile.",
              },
            }),
            makeDish({
              id: "D2",
              name: "Partial Dish",
              allergens: [
                { code: "gluten", display_name: "Gluten", status: "present_declared" },
                { code: "tree_nut", display_name: "Tree Nuts", status: "present_verified" },
                { code: "dairy", display_name: "Dairy", status: "unknown" },
              ],
              allergen_safety: {
                status: "partial",
                is_safe_for_restrictions: null,
                note: "Allergen metadata is partial or unverified; verify before ordering.",
              },
            }),
            makeDish({
              id: "D3",
              name: "Unverified Dish",
              allergen_safety: {
                status: "unverified",
                is_safe_for_restrictions: null,
                note: "Allergen metadata is partial or unverified; verify before ordering.",
              },
            }),
            invalidDish,
            missingSafetyDish,
          ],
        },
      ],
      pagination: { page: 1, page_size: 50, total_items: 5, total_pages: 1 },
    };

    vi.spyOn(discoveryService, "getRestaurantMenu").mockResolvedValue(response);

    renderMenuPage();

    expect(await screen.findByText("Verified Dish")).toBeInTheDocument();

    expect(screen.getByText("Allergen information verified.")).toBeInTheDocument();
    expect(
      screen.getByText("Some allergen information is unavailable. Please exercise caution.")
    ).toBeInTheDocument();
    // Unverified + invalid status + missing allergen_safety => 3 unverified messages
    expect(screen.getAllByText("Allergen information has not been verified.")).toHaveLength(3);

    // Known present allergens shown separately without dairy (unknown)
    expect(screen.getByText("Known allergens: Gluten, Tree Nuts")).toBeInTheDocument();

    // Never claim allergen-free from empty allergen arrays within the menu
    const main = screen.getByRole("main");
    expect(within(main).queryByText(/allergen[- ]free/i)).not.toBeInTheDocument();

    // No empty status banners
    const statuses = screen.getAllByRole("status");
    expect(statuses).toHaveLength(5);
    for (const banner of statuses) {
      expect(banner.textContent?.trim().length).toBeGreaterThan(0);
    }
  });

  it("preserves menu search, dietary filtering, and add-to-cart behaviour", async () => {
    const menuSpy = vi.spyOn(discoveryService, "getRestaurantMenu").mockResolvedValue({
      restaurant: BASE_RESTAURANT,
      categories: [
        {
          category: "unknown",
          dishes: [makeDish({ id: "D0001", name: "Idli Sambar (Combo)" })],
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
      subtotal_paise: 34300,
      currency: "INR",
    });

    renderMenuPage();

    expect(await screen.findByText("Idli Sambar (Combo)")).toBeInTheDocument();

    fireEvent.change(screen.getByPlaceholderText("Filter menu dishes..."), {
      target: { value: "Idli" },
    });
    fireEvent.change(await screen.findByLabelText("Dietary filter"), {
      target: { value: "veg" },
    });
    fireEvent.click(await screen.findByLabelText("Jain-friendly only"));

    await waitFor(() => {
      expect(menuSpy).toHaveBeenLastCalledWith("R001", {
        q: "Idli",
        veg_type: "veg",
        jain_friendly: true,
        page_size: 50,
      });
    });

    fireEvent.click(await screen.findByRole("button", { name: /Add to Cart/i }));
    expect(addSpy).toHaveBeenCalledWith("D0001", 1);
  });
});
