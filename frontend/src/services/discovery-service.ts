import { apiRequest } from "@/services/api-client";

export interface PaginationMeta {
  page: number;
  page_size: number;
  total_items: number;
  total_pages: number;
}

export interface RestaurantSummary {
  id: string;
  name: string;
  city: string;
  cuisine: string;
  description: string;
  lat: string | number;
  lng: string | number;
  rating: string | number;
  open_hours: string;
  operating_status: "open" | "closed" | "unknown";
  price_band: number;
}

export interface RestaurantListResponse {
  items: RestaurantSummary[];
  pagination: PaginationMeta;
  applied_filters: Record<string, unknown>;
}

export type AllergenVerificationStatus =
  | "verified_complete"
  | "partial"
  | "unverified";

export type DishAllergenLinkStatus =
  | "present_declared"
  | "present_verified"
  | "absent_verified"
  | "unknown";

export interface AllergenInfo {
  code: string;
  display_name: string;
  status: DishAllergenLinkStatus;
}

export interface AllergenSafetySummary {
  status: AllergenVerificationStatus;
  is_safe_for_restrictions: boolean | null;
  verification_source?: string | null;
  verified_at?: string | null;
  note: string;
}

export interface DishSummary {
  id: string;
  restaurant_id: string;
  restaurant_name?: string;
  city?: string;
  name: string;
  category?: string | null;
  veg_type: "veg" | "egg" | "nonveg" | "unknown";
  jain_friendly: boolean;
  spice_level: number;
  price_paise: number;
  prep_minutes: number;
  estimated_travel_minutes?: number | null;
  estimated_eta_minutes?: number | null;
  eta_is_simulated?: boolean;
  rating: string | number;
  availability_status: "available" | "unavailable" | "unknown";
  allergens?: AllergenInfo[];
  allergen_safety?: AllergenSafetySummary | null;
}

export interface MenuCategoryGroup {
  category: string | null;
  dishes: DishSummary[];
}

export interface RestaurantMenuResponse {
  restaurant: RestaurantSummary;
  categories: MenuCategoryGroup[];
  pagination: PaginationMeta;
}

export interface RestaurantSearchParams {
  q?: string;
  city?: string;
  cuisine?: string;
  operating_status?: string;
  max_price_paise?: number;
  sort_by?: "relevance" | "rating" | "price_band" | "name";
  sort_order?: "asc" | "desc";
  page?: number;
  page_size?: number;
}

function buildQuery(params: Record<string, unknown>): string {
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== "") {
      qs.set(k, String(v));
    }
  }
  const str = qs.toString();
  return str ? `?${str}` : "";
}

export const discoveryService = {
  listRestaurants: (params: RestaurantSearchParams = {}) =>
    apiRequest<RestaurantListResponse>(
      `/api/v1/restaurants${buildQuery(params as Record<string, unknown>)}`
    ),

  listPersonalizedRestaurants: (params: RestaurantSearchParams = {}) =>
    apiRequest<RestaurantListResponse>(
      `/api/v1/restaurants/personalized${buildQuery(params as Record<string, unknown>)}`
    ),

  getRestaurant: (restaurantId: string) =>
    apiRequest<RestaurantSummary>(`/api/v1/restaurants/${restaurantId}`),

  getRestaurantMenu: (
    restaurantId: string,
    params: {
      q?: string;
      veg_type?: string;
      jain_friendly?: boolean;
      max_price_paise?: number;
      page?: number;
      page_size?: number;
    } = {}
  ) =>
    apiRequest<RestaurantMenuResponse>(
      `/api/v1/restaurants/${restaurantId}/menu${buildQuery(params)}`
    ),
};

