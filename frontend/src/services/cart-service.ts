import { apiRequest } from "@/services/api-client";
import type { RestaurantSummary } from "@/services/discovery-service";
import type { TransactionApprovalResult } from "@/services/genie-service";

export interface ChargeLineItem {
  code: string;
  label: string;
  amount_paise: number;
  rule_status: "defined" | "not_defined";
  note: string;
}

export interface CartItemResponse {
  id: string;
  dish_id: string;
  dish_name: string;
  quantity: number;
  unit_price_paise_snapshot?: number;
  current_unit_price_paise?: number;
  unit_price_paise?: number;
  price_changed?: boolean;
  line_total_paise: number;
  availability_status: string;
  allergen_metadata_status: string;
}

export interface CartResponse {
  id?: string;
  cart_id?: string;
  status: string;
  cart_version: number;
  restaurant_name?: string | null;
  restaurant?: RestaurantSummary | null;
  items: CartItemResponse[];
  subtotal_paise: number;
  charges?: ChargeLineItem[];
  estimated_total_paise?: number;
  currency?: string;
}

export interface OrderPreviewResponse {
  preview_id: string;
  cart_id: string;
  cart_version: number;
  restaurant: RestaurantSummary;
  items: CartItemResponse[];
  subtotal_paise: number;
  charges?: ChargeLineItem[];
  charges_total_paise?: number;
  estimated_total_paise: number;
  currency?: string;
  expires_at: string;
  validation?: {
    availability_ok: boolean;
    dietary_ok: boolean;
    allergen_safety_ok: boolean;
    prices_current: boolean;
    issues: string[];
  };
  validation_summary?: {
    all_items_available: boolean;
    dietary_compatible: boolean;
    allergen_safe: boolean;
    notes: string[];
  };
}

export interface TransactionAuthorizationResponse extends TransactionApprovalResult {
  cart_id: string;
  cart_version: number;
  profile_version: number;
  delivery_city: string;
  address_snapshot: string;
  amount_paise: number;
  currency: string;
  requires_secondary_confirmation: boolean;
  expires_at: string;
}

export const cartService = {
  getCart: () => apiRequest<CartResponse>("/api/v1/cart"),

  addItem: (dishId: string, quantity = 1, expectedVersion?: number) =>
    apiRequest<CartResponse>("/api/v1/cart/items", {
      method: "POST",
      body: JSON.stringify({
        dish_id: dishId,
        quantity,
        ...(expectedVersion ? { expected_version: expectedVersion } : {}),
      }),
    }),

  updateItem: (itemId: string, quantity: number, expectedVersion: number) =>
    apiRequest<CartResponse>(`/api/v1/cart/items/${itemId}`, {
      method: "PATCH",
      body: JSON.stringify({ quantity, expected_version: expectedVersion }),
    }),

  removeItem: (itemId: string) =>
    apiRequest<CartResponse>(`/api/v1/cart/items/${itemId}`, {
      method: "DELETE",
    }),

  clearCart: () => apiRequest<CartResponse>("/api/v1/cart", { method: "DELETE" }),

  generatePreview: () =>
    apiRequest<OrderPreviewResponse>("/api/v1/cart/preview", { method: "POST" }),

  createTransactionAuthorization: (orderPreviewId: string, deliveryAddress?: string) =>
    apiRequest<TransactionAuthorizationResponse>("/api/v1/transactions/preview", {
      method: "POST",
      body: JSON.stringify({
        order_preview_id: orderPreviewId,
        ...(deliveryAddress ? { delivery_address: deliveryAddress } : {}),
      }),
    }),
};

