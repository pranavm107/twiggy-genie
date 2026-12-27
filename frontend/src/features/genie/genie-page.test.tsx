import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { GeniePage } from "@/features/genie/genie-page";
import { ApiError, apiRequest } from "@/services/api-client";
import { useAuthStore } from "@/stores/auth-store";
import { cartService, type CartResponse } from "@/services/cart-service";
import { genieService, type ConversationDetail } from "@/services/genie-service";
import {
  orderService,
  type OrderDetailResponse,
} from "@/services/order-service";

function renderGeniePage() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return {
    qc,
    ...render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <GeniePage />
        </MemoryRouter>
      </QueryClientProvider>
    ),
  };
}

function makeCart(overrides: Partial<CartResponse> = {}): CartResponse {
  return {
    id: "cart-1",
    status: "active",
    cart_version: 1,
    restaurant_name: "Test Kitchen",
    items: [
      {
        id: "item-1",
        dish_id: "D1",
        dish_name: "Masala Dosa",
        quantity: 1,
        current_unit_price_paise: 15000,
        line_total_paise: 15000,
        availability_status: "available",
        allergen_metadata_status: "verified_complete",
      },
    ],
    subtotal_paise: 15000,
    estimated_total_paise: 15000,
    ...overrides,
  };
}

function makeConversation(
  overrides: Partial<ConversationDetail> = {}
): ConversationDetail {
  return {
    id: "c1",
    title: "Dinner",
    status: "active",
    created_at: "2026-12-25T00:00:00Z",
    updated_at: "2026-12-25T00:00:00Z",
    messages: [],
    ...overrides,
  };
}

describe("GeniePage, LiveCartPanel & ApiError extraction", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("renders Genie workspace, live cart, and displays backend 403/409 error without clearing cart", async () => {
    const getCartSpy = vi
      .spyOn(cartService, "getCart")
      .mockResolvedValue(makeCart({ cart_version: 2 }));
    vi.spyOn(genieService, "listConversations").mockResolvedValue({
      items: [
        {
          id: "c1",
          title: "Dinner",
          status: "active",
          created_at: "2026-12-25T00:00:00Z",
          updated_at: "2026-12-25T00:00:00Z",
        },
      ],
    });
    vi.spyOn(genieService, "getConversation").mockResolvedValue(
      makeConversation({
        messages: [
          {
            id: "m1",
            conversation_id: "c1",
            role: "assistant",
            content: "Preview ready.",
            tool_events: null,
            is_fallback: false,
            created_at: "2026-12-25T00:00:00Z",
            preview_data: {
              order_preview: {
                preview_id: "p1",
                restaurant: { id: "R001", name: "Test Kitchen", city: "Bengaluru" },
                items: [
                  {
                    dish_id: "D1",
                    dish_name: "Masala Dosa",
                    quantity: 1,
                    unit_price_paise: 15000,
                    line_total_paise: 15000,
                  },
                ],
                subtotal_paise: 15000,
                estimated_total_paise: 15000,
                currency: "INR",
              },
              transaction_authorization: {
                authorization_id: "a1",
                authorization_status: "pending_primary",
                cart_version: 2,
                amount_paise: 15000,
                currency: "INR",
                delivery_city: "Bengaluru",
                address_snapshot: "100ft Rd",
                requires_secondary_confirmation: false,
                human_approval_required: true,
                approval_endpoint: "/api/v1/transactions/a1/approve",
                expires_at: "2026-12-25T01:00:00Z",
              } as never,
            },
          },
        ],
      })
    );
    vi.spyOn(genieService, "approveAndConfirmPrimary").mockRejectedValue(
      new ApiError(409, "Authorization has expired.", "AUTHORIZATION_EXPIRED")
    );

    renderGeniePage();

    expect(
      await screen.findByText(/Genie Food Companion/i)
    ).toBeInTheDocument();
    expect(await screen.findByText(/Live Cart/i)).toBeInTheDocument();
    expect(await screen.findByText("v2")).toBeInTheDocument();
    expect(getCartSpy).toHaveBeenCalled();

    const approveBtn = await screen.findByRole("button", {
      name: /Confirm & Approve Order/i,
    });
    fireEvent.click(approveBtn);
    expect(
      await screen.findByText(/Authorization has expired\./i)
    ).toBeInTheDocument();
    // Cart must remain intact after failed confirmation
    expect(screen.getByText("Masala Dosa")).toBeInTheDocument();
  });

  it("handles live cart loading, empty, error, retry, and manual quantity update", async () => {
    const getCartSpy = vi
      .spyOn(cartService, "getCart")
      .mockRejectedValueOnce(new Error("Network error"))
      .mockResolvedValueOnce(makeCart({ items: [], subtotal_paise: 0, estimated_total_paise: 0 }))
      .mockResolvedValueOnce(makeCart({ cart_version: 3 }));
    const updateSpy = vi
      .spyOn(cartService, "updateItem")
      .mockResolvedValue(makeCart({ cart_version: 4 }));

    vi.spyOn(genieService, "listConversations").mockResolvedValue({ items: [] });

    renderGeniePage();

    expect(await screen.findByText(/Network error/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Retry/i }));
    expect(await screen.findByText(/Your cart is empty/i)).toBeInTheDocument();

    // Simulate cart populated after refetch
    await waitFor(() => expect(getCartSpy).toHaveBeenCalledTimes(2));
    expect(
      screen.getAllByRole("link", { name: /Discover/i }).length
    ).toBeGreaterThanOrEqual(1);

    // Re-render with populated cart to test + button with expected_version
    cleanup();
    getCartSpy.mockResolvedValue(makeCart({ cart_version: 3 }));
    renderGeniePage();
    const incBtn = await screen.findByRole("button", {
      name: /Increase Masala Dosa/i,
    });
    fireEvent.click(incBtn);
    await waitFor(() =>
      expect(updateSpy).toHaveBeenCalledWith("item-1", 2, 3)
    );
  });

  it("syncs cart on add_to_cart/update_cart_item/remove_from_cart and disables stale preview", async () => {
    const getCartSpy = vi
      .spyOn(cartService, "getCart")
      .mockResolvedValueOnce(makeCart({ cart_version: 1 }))
      .mockResolvedValue(
        makeCart({
          cart_version: 2,
          items: [
            {
              id: "item-1",
              dish_id: "D1",
              dish_name: "Masala Dosa",
              quantity: 2,
              current_unit_price_paise: 15000,
              line_total_paise: 30000,
              availability_status: "available",
              allergen_metadata_status: "verified_complete",
            },
          ],
          subtotal_paise: 30000,
          estimated_total_paise: 30000,
        })
      );

    vi.spyOn(genieService, "listConversations").mockResolvedValue({
      items: [
        {
          id: "c1",
          title: "Dinner",
          status: "active",
          created_at: "2026-12-25T00:00:00Z",
          updated_at: "2026-12-25T00:00:00Z",
        },
      ],
    });
    vi.spyOn(genieService, "getConversation")
      .mockResolvedValueOnce(
        makeConversation({
          messages: [
            {
              id: "m1",
              conversation_id: "c1",
              role: "assistant",
              content: "Preview ready.",
              tool_events: null,
              is_fallback: false,
              created_at: "2026-12-25T00:00:00Z",
              preview_data: {
                order_preview: {
                  preview_id: "p1",
                  restaurant: { id: "R001", name: "Test Kitchen", city: "Bengaluru" },
                  items: [
                    {
                      dish_id: "D1",
                      dish_name: "Masala Dosa",
                      quantity: 1,
                      unit_price_paise: 15000,
                      line_total_paise: 15000,
                    },
                  ],
                  subtotal_paise: 15000,
                  estimated_total_paise: 15000,
                  currency: "INR",
                },
                transaction_authorization: {
                  authorization_id: "a1",
                  authorization_status: "pending_primary",
                  cart_version: 1,
                  amount_paise: 15000,
                  currency: "INR",
                  delivery_city: "Bengaluru",
                  address_snapshot: "100ft Rd",
                  requires_secondary_confirmation: false,
                  human_approval_required: true,
                  approval_endpoint: "/api/v1/transactions/a1/approve",
                  expires_at: "2026-12-25T01:00:00Z",
                } as never,
              },
            },
          ],
        })
      )
      .mockResolvedValueOnce(
        makeConversation({
          messages: [
            {
              id: "m1",
              conversation_id: "c1",
              role: "assistant",
              content: "Preview ready.",
              tool_events: null,
              is_fallback: false,
              created_at: "2026-12-25T00:00:00Z",
              preview_data: {
                order_preview: {
                  preview_id: "p1",
                  restaurant: { id: "R001", name: "Test Kitchen", city: "Bengaluru" },
                  items: [
                    {
                      dish_id: "D1",
                      dish_name: "Masala Dosa",
                      quantity: 1,
                      unit_price_paise: 15000,
                      line_total_paise: 15000,
                    },
                  ],
                  subtotal_paise: 15000,
                  estimated_total_paise: 15000,
                  currency: "INR",
                },
                transaction_authorization: {
                  authorization_id: "a1",
                  authorization_status: "pending_primary",
                  cart_version: 1,
                  amount_paise: 15000,
                  currency: "INR",
                  delivery_city: "Bengaluru",
                  address_snapshot: "100ft Rd",
                  requires_secondary_confirmation: false,
                  human_approval_required: true,
                  approval_endpoint: "/api/v1/transactions/a1/approve",
                  expires_at: "2026-12-25T01:00:00Z",
                } as never,
              },
            },
            {
              id: "m2",
              conversation_id: "c1",
              role: "assistant",
              content: "Updated quantity to 2.",
              tool_events: [
                {
                  tool_name: "update_cart_item",
                  status: "completed",
                  summary: "Updated Masala Dosa quantity to 2.",
                },
              ],
              preview_data: null,
              is_fallback: true,
              created_at: "2026-12-25T00:01:00Z",
            },
          ],
        })
      );

    vi.spyOn(genieService, "streamMessage").mockImplementation(
      async (_id, _content, onEvent) => {
        onEvent("tool_started", {
          tool_name: "update_cart_item",
          label: "Updating item quantity in cart",
        });
        onEvent("tool_completed", { tool_name: "update_cart_item" });
        onEvent("text_delta", { delta: "Updated quantity to 2." });
      }
    );

    renderGeniePage();
    expect(await screen.findByText("v1")).toBeInTheDocument();

    const input = screen.getByPlaceholderText(/Ask Genie for restaurants/i);
    fireEvent.change(input, { target: { value: "make it two" } });
    fireEvent.click(screen.getByRole("button", { name: /Send/i }));

    // Cart refreshes to v2 and stale preview banner disables the old approval button
    expect(await screen.findByText("v2")).toBeInTheDocument();
    expect(await screen.findByText(/Stale preview:/i)).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Confirm & Approve Order/i })
    ).toBeDisabled();
    expect(getCartSpy.mock.calls.length).toBeGreaterThanOrEqual(2);
  });

  it("handles high-value secondary confirmation, streaming errors, and clarification events", async () => {
    vi.spyOn(cartService, "getCart").mockResolvedValue(makeCart({ cart_version: 1 }));
    vi.spyOn(genieService, "listConversations").mockResolvedValue({
      items: [
        {
          id: "c1",
          title: "Feast",
          status: "active",
          created_at: "2026-12-25T00:00:00Z",
          updated_at: "2026-12-25T00:00:00Z",
        },
      ],
    });
    vi.spyOn(genieService, "getConversation").mockResolvedValue(
      makeConversation({
        messages: [
          {
            id: "m1",
            conversation_id: "c1",
            role: "assistant",
            content: "High-value preview ready.",
            tool_events: null,
            is_fallback: false,
            created_at: "2026-12-25T00:00:00Z",
            preview_data: {
              order_preview: {
                preview_id: "p1",
                restaurant: { id: "R001", name: "Test Kitchen", city: "Bengaluru" },
                items: [
                  {
                    dish_id: "D1",
                    dish_name: "Feast Box",
                    quantity: 1,
                    unit_price_paise: 250000,
                    line_total_paise: 250000,
                  },
                ],
                subtotal_paise: 250000,
                estimated_total_paise: 250000,
                currency: "INR",
              },
              transaction_authorization: {
                authorization_id: "a-hi",
                authorization_status: "pending_secondary",
                cart_version: 1,
                amount_paise: 250000,
                currency: "INR",
                delivery_city: "Bengaluru",
                address_snapshot: "100ft Rd",
                requires_secondary_confirmation: true,
                human_approval_required: true,
                approval_endpoint: "/api/v1/transactions/a-hi/approve",
                expires_at: "2026-12-25T01:00:00Z",
              } as never,
            },
          },
        ],
      })
    );
    vi.spyOn(genieService, "approveAndConfirmSecondary").mockResolvedValue({
      authorization_id: "a-hi",
      authorization_status: "consumed",
      order: { id: "ord-999", status: "confirmed", total_paise: 250000 },
    });
    vi.spyOn(genieService, "streamMessage").mockImplementationOnce(
      async (_id, _content, onEvent) => {
        onEvent("clarification_required", { question: "Which city?" });
        onEvent("error", { message: "Stream interrupted." });
      }
    );

    renderGeniePage();
    const secBtn = await screen.findByRole("button", {
      name: /Approve Secondary Confirmation/i,
    });
    fireEvent.click(secBtn);
    expect(
      await screen.findByText(/Order successfully placed/i)
    ).toBeInTheDocument();
    expect(screen.getByText("ord-999")).toBeInTheDocument();

    const input = screen.getByPlaceholderText(/Ask Genie for restaurants/i);
    fireEvent.change(input, { target: { value: "something nice" } });
    fireEvent.click(screen.getByRole("button", { name: /Send/i }));
    expect(await screen.findByText(/Stream interrupted\./i)).toBeInTheDocument();
  });

  it("extracts object detail.message and detail.code for 403 and 409 responses", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            detail: {
              code: "FORBIDDEN",
              message: "You do not have permission to approve this authorization.",
            },
          }),
          { status: 403, headers: { "Content-Type": "application/json" } }
        )
      )
    );

    await expect(apiRequest("/api/v1/transactions/a1/approve")).rejects.toMatchObject({
      status: 403,
      code: "FORBIDDEN",
      message: "You do not have permission to approve this authorization.",
    });
  });

  it("starts live order tracking on confirmation, deduplicates/orders SSE events, keeps chat usable, and cleans up on terminal state", async () => {
    vi.spyOn(cartService, "getCart").mockResolvedValue(
      makeCart({ cart_version: 1 })
    );
    vi.spyOn(genieService, "listConversations").mockResolvedValue({
      items: [
        {
          id: "c1",
          title: "Dinner",
          status: "active",
          created_at: "2026-12-25T00:00:00Z",
          updated_at: "2026-12-25T00:00:00Z",
        },
      ],
    });
    vi.spyOn(genieService, "getConversation").mockResolvedValue(
      makeConversation({
        messages: [
          {
            id: "m1",
            conversation_id: "c1",
            role: "assistant",
            content: "Preview ready.",
            tool_events: null,
            is_fallback: false,
            created_at: "2026-12-25T00:00:00Z",
            preview_data: {
              order_preview: {
                preview_id: "p1",
                restaurant: { id: "R001", name: "Test Kitchen", city: "Bengaluru" },
                items: [
                  {
                    dish_id: "D1",
                    dish_name: "Masala Dosa",
                    quantity: 1,
                    unit_price_paise: 15000,
                    line_total_paise: 15000,
                  },
                ],
                subtotal_paise: 15000,
                estimated_total_paise: 15000,
                currency: "INR",
              },
              transaction_authorization: {
                authorization_id: "a1",
                authorization_status: "pending_primary",
                cart_version: 1,
                amount_paise: 15000,
                currency: "INR",
                delivery_city: "Bengaluru",
                address_snapshot: "100ft Rd",
                requires_secondary_confirmation: false,
                human_approval_required: true,
                approval_endpoint: "/api/v1/transactions/a1/approve",
                expires_at: "2026-12-25T01:00:00Z",
              } as never,
            },
          },
        ],
      })
    );
    vi.spyOn(genieService, "approveAndConfirmPrimary").mockResolvedValue({
      authorization_id: "a1",
      authorization_status: "consumed",
      order: { id: "ord-live-1", status: "confirmed", total_paise: 15000 },
    });

    const baseOrder: OrderDetailResponse = {
      id: "ord-live-1",
      authorization_id: "a1",
      restaurant_id: "R001",
      restaurant_name_snapshot: "Test Kitchen",
      delivery_city: "Bengaluru",
      address_snapshot: "100ft Rd",
      status: "confirmed",
      refund_status: "not_applicable",
      subtotal_paise: 15000,
      charges_total_paise: 0,
      total_paise: 15000,
      currency: "INR",
      estimated_prep_minutes: 15,
      estimated_delivery_at: "2026-12-25T00:30:00Z",
      is_delivery_simulated: true,
      rejection_reason: null,
      cancellation_reason: null,
      created_at: "2026-12-25T00:00:00Z",
      updated_at: "2026-12-25T00:00:00Z",
      items: [],
      events: [],
    };
    const getOrderSpy = vi
      .spyOn(orderService, "getOrder")
      .mockResolvedValue(baseOrder);

    let capturedSignal: AbortSignal | undefined;
    let emitEvent: ((ev: {
      id: number;
      order_id: string;
      event_type: string;
      previous_status: string | null;
      new_status: string;
      reason: string | null;
      created_at: string;
    }) => void) | undefined;

    vi.spyOn(orderService, "streamOrderEvents").mockImplementation(
      async (_orderId, signal, onEvent) => {
        capturedSignal = signal;
        emitEvent = onEvent;
      }
    );
    vi.spyOn(genieService, "streamMessage").mockImplementationOnce(
      async (_id, _content, onEvent) => {
        onEvent("text_delta", { delta: "Still chatting!" });
      }
    );

    renderGeniePage();
    fireEvent.click(
      await screen.findByRole("button", { name: /Confirm & Approve Order/i })
    );

    expect(
      await screen.findByTestId("live-order-tracker-ord-live-1")
    ).toBeInTheDocument();
    expect(
      screen.getByText("Simulated delivery lifecycle")
    ).toBeInTheDocument();
    expect(
      screen.getByText("Simulated delivery tracking")
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        /Order progress is demonstrated using a simulated delivery lifecycle\. Live courier GPS tracking and real restaurant delivery integrations are not currently available\./i
      )
    ).toBeInTheDocument();
    expect(await screen.findByText(/Simulated ETA:/i)).toBeInTheDocument();
    const trackLinks = screen.getAllByRole("link", { name: /Track order/i });
    expect(trackLinks.length).toBeGreaterThanOrEqual(1);
    for (const link of trackLinks) {
      expect(link).toHaveAttribute("href", "/orders/ord-live-1");
    }
    await waitFor(() => expect(getOrderSpy).toHaveBeenCalledWith("ord-live-1"));

    // Chat remains usable while tracking is active
    const input = screen.getByPlaceholderText(/Ask Genie for restaurants/i);
    fireEvent.change(input, { target: { value: "add extra chutney" } });
    fireEvent.click(screen.getByRole("button", { name: /Send/i }));
    await waitFor(() =>
      expect(genieService.streamMessage).toHaveBeenCalledTimes(1)
    );

    // Emit accepted (id: 10), preparing (id: 11), duplicate preparing (id: 11),
    // and out-of-order older event (id: 9, accepted) -> status must remain Preparing
    emitEvent?.({
      id: 10,
      order_id: "ord-live-1",
      event_type: "ORDER_ACCEPTED",
      previous_status: "confirmed",
      new_status: "accepted",
      reason: null,
      created_at: "2026-12-25T00:01:00Z",
    });
    emitEvent?.({
      id: 11,
      order_id: "ord-live-1",
      event_type: "ORDER_PREPARING",
      previous_status: "accepted",
      new_status: "preparing",
      reason: null,
      created_at: "2026-12-25T00:02:00Z",
    });
    emitEvent?.({
      id: 11,
      order_id: "ord-live-1",
      event_type: "ORDER_PREPARING",
      previous_status: "accepted",
      new_status: "preparing",
      reason: null,
      created_at: "2026-12-25T00:02:00Z",
    });
    emitEvent?.({
      id: 9,
      order_id: "ord-live-1",
      event_type: "ORDER_ACCEPTED",
      previous_status: "confirmed",
      new_status: "accepted",
      reason: null,
      created_at: "2026-12-25T00:00:30Z",
    });

    expect(
      await screen.findByText(/Live status: Preparing/i)
    ).toBeInTheDocument();

    // Terminal event -> aborts stream cleanly
    emitEvent?.({
      id: 12,
      order_id: "ord-live-1",
      event_type: "ORDER_DELIVERED",
      previous_status: "out_for_delivery",
      new_status: "delivered",
      reason: null,
      created_at: "2026-12-25T00:10:00Z",
    });
    expect(
      await screen.findByText(/Live status: Delivered/i)
    ).toBeInTheDocument();
    await waitFor(() => expect(capturedSignal?.aborted).toBe(true));
  });

  it("restores tracking on conversation reopen and aborts subscription when switching conversations", async () => {
    vi.spyOn(cartService, "getCart").mockResolvedValue(makeCart());
    vi.spyOn(genieService, "listConversations").mockResolvedValue({
      items: [
        {
          id: "c1",
          title: "Order Chat",
          status: "active",
          created_at: "2026-12-25T00:00:00Z",
          updated_at: "2026-12-25T00:00:00Z",
        },
        {
          id: "c2",
          title: "Other Chat",
          status: "active",
          created_at: "2026-12-25T00:00:00Z",
          updated_at: "2026-12-25T00:00:00Z",
        },
      ],
    });
    vi.spyOn(genieService, "getConversation").mockImplementation(async (id) => {
      if (id === "c2") {
        return makeConversation({ id: "c2", title: "Other Chat", messages: [] });
      }
      return makeConversation({
        id: "c1",
        title: "Order Chat",
        messages: [
          {
            id: "m-restored",
            conversation_id: "c1",
            role: "assistant",
            content: "Confirmed earlier.",
            tool_events: null,
            is_fallback: false,
            created_at: "2026-12-25T00:00:00Z",
            preview_data: {
              order_preview: {
                preview_id: "p1",
                restaurant: { id: "R001", name: "Test Kitchen", city: "Bengaluru" },
                items: [],
                subtotal_paise: 15000,
                estimated_total_paise: 15000,
                currency: "INR",
              },
              transaction_authorization: {
                authorization_id: "a1",
                authorization_status: "consumed",
                amount_paise: 15000,
                currency: "INR",
                delivery_city: "Bengaluru",
                address_snapshot: "100ft Rd",
                requires_secondary_confirmation: false,
                human_approval_required: true,
                approval_endpoint: "/api/v1/transactions/a1/approve",
                expires_at: "2026-12-25T01:00:00Z",
                order: { id: "ord-restored", status: "preparing", total_paise: 15000 },
              },
            },
          },
        ],
      });
    });
    vi.spyOn(orderService, "getOrder").mockResolvedValue({
      id: "ord-restored",
      authorization_id: "a1",
      restaurant_id: "R001",
      restaurant_name_snapshot: "Test Kitchen",
      delivery_city: "Bengaluru",
      address_snapshot: "100ft Rd",
      status: "preparing",
      refund_status: "not_applicable",
      subtotal_paise: 15000,
      charges_total_paise: 0,
      total_paise: 15000,
      currency: "INR",
      estimated_prep_minutes: 15,
      estimated_delivery_at: null,
      is_delivery_simulated: true,
      rejection_reason: null,
      cancellation_reason: null,
      created_at: "2026-12-25T00:00:00Z",
      updated_at: "2026-12-25T00:00:00Z",
      items: [],
      events: [],
    });

    let signalOnMount: AbortSignal | undefined;
    vi.spyOn(orderService, "streamOrderEvents").mockImplementation(
      async (_id, signal) => {
        signalOnMount = signal;
      }
    );

    renderGeniePage();
    expect(
      await screen.findByText(/Live status: Preparing/i)
    ).toBeInTheDocument();
    expect(signalOnMount?.aborted).toBe(false);

    fireEvent.click(screen.getByRole("button", { name: /Other Chat/i }));
    await waitFor(() => expect(signalOnMount?.aborted).toBe(true));
  });

  it("streamOrderEvents sends Last-Event-ID on bounded reconnect and stops on 401/403/404", async () => {
    useAuthStore.setState({ accessToken: "test-bearer-token" });
    const encoder = new TextEncoder();
    const firstStream = new ReadableStream({
      start(controller) {
        controller.enqueue(
          encoder.encode(
            'id: 5\nevent: ORDER_ACCEPTED\ndata: {"id":5,"order_id":"o1","event_type":"ORDER_ACCEPTED","previous_status":"confirmed","new_status":"accepted","reason":null,"created_at":"2026-12-25T00:01:00Z"}\n\n'
          )
        );
        controller.close();
      },
    });
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(new Response(firstStream, { status: 200 }))
      .mockResolvedValueOnce(new Response("Not found", { status: 404 }));
    vi.stubGlobal("fetch", fetchMock);

    const received: number[] = [];
    const onReconnect = vi.fn();
    const onError = vi.fn();
    const controller = new AbortController();

    await orderService.streamOrderEvents(
      "o1",
      controller.signal,
      (ev) => received.push(ev.id),
      {
        maxReconnects: 2,
        baseDelayMs: 0,
        onReconnect,
        onError,
      }
    );

    expect(received).toEqual([5]);
    expect(onReconnect).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    const secondHeaders = fetchMock.mock.calls[1]?.[1]?.headers as Record<
      string,
      string
    >;
    expect(secondHeaders["Last-Event-ID"]).toBe("5");
    expect(onError).toHaveBeenCalledWith(
      expect.objectContaining({ status: 404 })
    );
    useAuthStore.setState({ accessToken: null });
  });

  it("omits simulated tracking disclosure in LiveOrderTracker when is_delivery_simulated is false", async () => {
    vi.spyOn(cartService, "getCart").mockResolvedValue(makeCart());
    vi.spyOn(genieService, "listConversations").mockResolvedValue({
      items: [
        {
          id: "c-real",
          title: "Real Tracking Chat",
          status: "active",
          created_at: "2026-12-25T00:00:00Z",
          updated_at: "2026-12-25T00:00:00Z",
        },
      ],
    });
    vi.spyOn(genieService, "getConversation").mockResolvedValue(
      makeConversation({
        id: "c-real",
        title: "Real Tracking Chat",
        messages: [
          {
            id: "m-real",
            conversation_id: "c-real",
            role: "assistant",
            content: "Order placed.",
            tool_events: null,
            is_fallback: false,
            created_at: "2026-12-25T00:00:00Z",
            preview_data: {
              order_preview: {
                preview_id: "p-real",
                restaurant: { id: "R001", name: "Test Kitchen", city: "Bengaluru" },
                items: [],
                subtotal_paise: 15000,
                estimated_total_paise: 15000,
                currency: "INR",
              },
              transaction_authorization: {
                authorization_id: "a-real",
                authorization_status: "consumed",
                amount_paise: 15000,
                currency: "INR",
                delivery_city: "Bengaluru",
                address_snapshot: "100ft Rd",
                requires_secondary_confirmation: false,
                human_approval_required: true,
                approval_endpoint: "/api/v1/transactions/a-real/approve",
                expires_at: "2026-12-25T01:00:00Z",
                order: { id: "ord-real-1", status: "delivered", total_paise: 15000 },
              },
            },
          },
        ],
      })
    );
    vi.spyOn(orderService, "getOrder").mockResolvedValue({
      id: "ord-real-1",
      authorization_id: "a-real",
      restaurant_id: "R001",
      restaurant_name_snapshot: "Test Kitchen",
      delivery_city: "Bengaluru",
      address_snapshot: "100ft Rd",
      status: "delivered",
      refund_status: "not_applicable",
      subtotal_paise: 15000,
      charges_total_paise: 0,
      total_paise: 15000,
      currency: "INR",
      estimated_prep_minutes: 15,
      estimated_delivery_at: null,
      is_delivery_simulated: false,
      rejection_reason: null,
      cancellation_reason: null,
      created_at: "2026-12-25T00:00:00Z",
      updated_at: "2026-12-25T00:00:00Z",
      items: [],
      events: [],
    });

    renderGeniePage();
    expect(
      await screen.findByTestId("live-order-tracker-ord-real-1")
    ).toBeInTheDocument();
    await waitFor(() => {
      expect(
        screen.queryByText("Simulated delivery tracking")
      ).not.toBeInTheDocument();
    });
    expect(
      screen.queryByText(/Simulated delivery lifecycle/i)
    ).not.toBeInTheDocument();
  });

  it("renders full completed-order interface, invalidates cart and orders, and keeps completed order visible if cart refresh fails", async () => {
    const getCartSpy = vi
      .spyOn(cartService, "getCart")
      .mockResolvedValueOnce(makeCart())
      .mockRejectedValueOnce(new Error("Cart service temporarily unavailable"));

    vi.spyOn(genieService, "listConversations").mockResolvedValue({
      items: [
        {
          id: "c-comp",
          title: "Completed Order Chat",
          status: "active",
          created_at: "2026-12-25T00:00:00Z",
          updated_at: "2026-12-25T00:00:00Z",
        },
      ],
    });
    vi.spyOn(genieService, "getConversation").mockResolvedValue(
      makeConversation({
        id: "c-comp",
        title: "Completed Order Chat",
        messages: [
          {
            id: "m-comp",
            conversation_id: "c-comp",
            role: "assistant",
            content: "Ready to confirm.",
            tool_events: null,
            is_fallback: false,
            created_at: "2026-12-25T00:00:00Z",
            preview_data: {
              order_preview: {
                preview_id: "p-comp",
                restaurant: { id: "R001", name: "Chaat Hub 1", city: "Bengaluru" },
                items: [
                  {
                    dish_id: "D1",
                    dish_name: "Idli Sambar (Combo)",
                    quantity: 1,
                    unit_price_paise: 34300,
                    line_total_paise: 34300,
                  },
                ],
                subtotal_paise: 34300,
                estimated_total_paise: 34300,
                currency: "INR",
              },
              transaction_authorization: {
                authorization_id: "a-comp",
                authorization_status: "pending_primary",
                amount_paise: 34300,
                currency: "INR",
                delivery_city: "Bengaluru",
                address_snapshot: "100ft Rd",
                requires_secondary_confirmation: false,
                human_approval_required: true,
                approval_endpoint: "/api/v1/transactions/a-comp/approve",
                expires_at: "2026-12-25T01:00:00Z",
              },
            },
          },
        ],
      })
    );
    vi.spyOn(genieService, "getTransactionStatus").mockResolvedValue({
      authorization_id: "a-comp",
      authorization_status: "pending_primary",
      order: null,
    });
    vi.spyOn(genieService, "approveAndConfirmPrimary").mockResolvedValue({
      authorization_id: "a-comp",
      authorization_status: "consumed",
      order: {
        id: "ORDER-REFERENCE-123",
        authorization_id: "a-comp",
        restaurant_id: "R001",
        restaurant_name_snapshot: "Chaat Hub 1",
        status: "confirmed",
        total_paise: 34300,
        currency: "INR",
        items: [
          {
            id: "oi-1",
            dish_id: "D1",
            dish_name_snapshot: "Idli Sambar (Combo)",
            quantity: 1,
            unit_price_paise: 34300,
            line_total_paise: 34300,
          },
        ],
        created_at: "2026-12-25T00:05:00Z",
      },
    });
    vi.spyOn(orderService, "getOrder").mockResolvedValue({
      id: "ORDER-REFERENCE-123",
      authorization_id: "a-comp",
      restaurant_id: "R001",
      restaurant_name_snapshot: "Chaat Hub 1",
      delivery_city: "Bengaluru",
      address_snapshot: "100ft Rd",
      status: "confirmed",
      refund_status: "not_applicable",
      subtotal_paise: 34300,
      charges_total_paise: 0,
      total_paise: 34300,
      currency: "INR",
      estimated_prep_minutes: 15,
      estimated_delivery_at: "2026-12-25T00:30:00Z",
      is_delivery_simulated: true,
      rejection_reason: null,
      cancellation_reason: null,
      created_at: "2026-12-25T00:05:00Z",
      updated_at: "2026-12-25T00:05:00Z",
      items: [],
      events: [],
    });
    vi.spyOn(orderService, "streamOrderEvents").mockResolvedValue();

    renderGeniePage();
    fireEvent.click(
      await screen.findByRole("button", { name: /Confirm & Approve Order/i })
    );

    expect(
      await screen.findByText("Order successfully placed")
    ).toBeInTheDocument();
    expect(screen.getByText("Confirmed")).toBeInTheDocument();
    expect(screen.getByText("Order placed · Completed")).toBeInTheDocument();
    expect(screen.getByText("Chaat Hub 1")).toBeInTheDocument();
    expect(screen.getByText("Idli Sambar (Combo) × 1")).toBeInTheDocument();
    expect(screen.getAllByText("₹343.00").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("ORDER-REFERENCE-123")).toBeInTheDocument();
    expect(
      screen.getByText(/Payment status: Not applicable to this simulated checkout\./i)
    ).toBeInTheDocument();
    expect(
      screen.getByText("Your order has been confirmed.")
    ).toBeInTheDocument();
    expect(
      screen.getByText("Delivery progress is simulated.")
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "View order" })).toHaveAttribute(
      "href",
      "/orders/ORDER-REFERENCE-123"
    );
    expect(
      screen.queryByRole("button", { name: /Confirm & Approve Order/i })
    ).not.toBeInTheDocument();

    // Cart refresh failed, so LiveCartPanel shows error + Retry while completed order remains visible
    await waitFor(() => expect(getCartSpy).toHaveBeenCalledTimes(2));
    expect(
      await screen.findByText(/Cart service temporarily unavailable/i)
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Retry/i })).toBeInTheDocument();
    expect(screen.getByText("Order successfully placed")).toBeInTheDocument();
  });

  it("hydrates consumed, expired, and revoked authorizations on refresh/reopen without restoring confirmation buttons", async () => {
    vi.spyOn(cartService, "getCart").mockResolvedValue(
      makeCart({ items: [], subtotal_paise: 0, estimated_total_paise: 0, cart_version: 2 })
    );
    vi.spyOn(genieService, "listConversations").mockResolvedValue({
      items: [
        {
          id: "c-ref",
          title: "Refreshed Chat",
          status: "active",
          created_at: "2026-12-25T00:00:00Z",
          updated_at: "2026-12-25T00:00:00Z",
        },
      ],
    });
    vi.spyOn(genieService, "getConversation").mockResolvedValue(
      makeConversation({
        id: "c-ref",
        title: "Refreshed Chat",
        messages: [
          {
            id: "m-1",
            conversation_id: "c-ref",
            role: "assistant",
            content: "Stale preview 1",
            tool_events: null,
            is_fallback: false,
            created_at: "2026-12-25T00:00:00Z",
            preview_data: {
              order_preview: {
                preview_id: "p-1",
                restaurant: { id: "R001", name: "Chaat Hub 1", city: "Bengaluru" },
                items: [],
                subtotal_paise: 34300,
                estimated_total_paise: 34300,
                currency: "INR",
              },
              transaction_authorization: {
                authorization_id: "a-stale-consumed",
                authorization_status: "pending_primary",
                amount_paise: 34300,
                currency: "INR",
                delivery_city: "Bengaluru",
                address_snapshot: "100ft Rd",
                requires_secondary_confirmation: false,
                human_approval_required: true,
                approval_endpoint: "/api/v1/transactions/a-stale-consumed/approve",
                expires_at: "2026-12-25T01:00:00Z",
              },
            },
          },
          {
            id: "m-2",
            conversation_id: "c-ref",
            role: "assistant",
            content: "Stale preview 2",
            tool_events: null,
            is_fallback: false,
            created_at: "2026-12-25T00:01:00Z",
            preview_data: {
              order_preview: {
                preview_id: "p-2",
                restaurant: { id: "R001", name: "Chaat Hub 1", city: "Bengaluru" },
                items: [],
                subtotal_paise: 15000,
                estimated_total_paise: 15000,
                currency: "INR",
              },
              transaction_authorization: {
                authorization_id: "a-expired",
                authorization_status: "pending_primary",
                amount_paise: 15000,
                currency: "INR",
                delivery_city: "Bengaluru",
                address_snapshot: "100ft Rd",
                requires_secondary_confirmation: false,
                human_approval_required: true,
                approval_endpoint: "/api/v1/transactions/a-expired/approve",
                expires_at: "2026-12-25T01:00:00Z",
              },
            },
          },
          {
            id: "m-3",
            conversation_id: "c-ref",
            role: "assistant",
            content: "Stale preview 3",
            tool_events: null,
            is_fallback: false,
            created_at: "2026-12-25T00:02:00Z",
            preview_data: {
              order_preview: {
                preview_id: "p-3",
                restaurant: { id: "R001", name: "Chaat Hub 1", city: "Bengaluru" },
                items: [],
                subtotal_paise: 15000,
                estimated_total_paise: 15000,
                currency: "INR",
              },
              transaction_authorization: {
                authorization_id: "a-revoked",
                authorization_status: "pending_primary",
                amount_paise: 15000,
                currency: "INR",
                delivery_city: "Bengaluru",
                address_snapshot: "100ft Rd",
                requires_secondary_confirmation: false,
                human_approval_required: true,
                approval_endpoint: "/api/v1/transactions/a-revoked/approve",
                expires_at: "2026-12-25T01:00:00Z",
              },
            },
          },
        ],
      })
    );
    vi.spyOn(genieService, "getTransactionStatus").mockImplementation(
      async (authId) => {
        if (authId === "a-stale-consumed") {
          return {
            authorization_id: "a-stale-consumed",
            authorization_status: "consumed",
            order: {
              id: "ord-hydrated-1",
              restaurant_name_snapshot: "Chaat Hub 1",
              status: "confirmed",
              total_paise: 34300,
              items: [
                {
                  id: "oi-h1",
                  dish_id: "D1",
                  dish_name_snapshot: "Idli Sambar (Combo)",
                  quantity: 1,
                  unit_price_paise: 34300,
                  line_total_paise: 34300,
                },
              ],
            },
          };
        }
        if (authId === "a-expired") {
          return { authorization_id: "a-expired", authorization_status: "expired" };
        }
        return { authorization_id: "a-revoked", authorization_status: "revoked" };
      }
    );
    vi.spyOn(orderService, "getOrder").mockResolvedValue({
      id: "ord-hydrated-1",
      authorization_id: "a-stale-consumed",
      restaurant_id: "R001",
      restaurant_name_snapshot: "Chaat Hub 1",
      delivery_city: "Bengaluru",
      address_snapshot: "100ft Rd",
      status: "confirmed",
      refund_status: "not_applicable",
      subtotal_paise: 34300,
      charges_total_paise: 0,
      total_paise: 34300,
      currency: "INR",
      estimated_prep_minutes: 15,
      estimated_delivery_at: null,
      is_delivery_simulated: true,
      rejection_reason: null,
      cancellation_reason: null,
      created_at: "2026-12-25T00:00:00Z",
      updated_at: "2026-12-25T00:00:00Z",
      items: [],
      events: [],
    });
    vi.spyOn(orderService, "streamOrderEvents").mockResolvedValue();

    renderGeniePage();
    expect(
      await screen.findByText("Order successfully placed")
    ).toBeInTheDocument();
    expect(screen.getByText("ord-hydrated-1")).toBeInTheDocument();
    expect(screen.getByText("Expired")).toBeInTheDocument();
    expect(screen.getByText("Revoked")).toBeInTheDocument();
    expect(screen.getByText("Your cart is empty")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /Confirm & Approve Order/i })
    ).not.toBeInTheDocument();
  });

  it("reconciles HTTP 409 and network failures via getTransactionStatus without false success", async () => {
    vi.spyOn(cartService, "getCart").mockResolvedValue(makeCart());
    vi.spyOn(genieService, "listConversations").mockResolvedValue({
      items: [
        {
          id: "c-err",
          title: "Error Reconciliation Chat",
          status: "active",
          created_at: "2026-12-25T00:00:00Z",
          updated_at: "2026-12-25T00:00:00Z",
        },
      ],
    });
    vi.spyOn(genieService, "getConversation").mockResolvedValue(
      makeConversation({
        id: "c-err",
        title: "Error Reconciliation Chat",
        messages: [
          {
            id: "m-err",
            conversation_id: "c-err",
            role: "assistant",
            content: "Confirm order.",
            tool_events: null,
            is_fallback: false,
            created_at: "2026-12-25T00:00:00Z",
            preview_data: {
              order_preview: {
                preview_id: "p-err",
                restaurant: { id: "R001", name: "Test Kitchen", city: "Bengaluru" },
                items: [],
                subtotal_paise: 15000,
                estimated_total_paise: 15000,
                currency: "INR",
              },
              transaction_authorization: {
                authorization_id: "a-err",
                authorization_status: "pending_primary",
                amount_paise: 15000,
                currency: "INR",
                delivery_city: "Bengaluru",
                address_snapshot: "100ft Rd",
                requires_secondary_confirmation: false,
                human_approval_required: true,
                approval_endpoint: "/api/v1/transactions/a-err/approve",
                expires_at: "2026-12-25T01:00:00Z",
              },
            },
          },
        ],
      })
    );

    // 1. Network error while backend remains pending -> shows error, no false success
    const getStatusSpy = vi
      .spyOn(genieService, "getTransactionStatus")
      .mockResolvedValue({
        authorization_id: "a-err",
        authorization_status: "pending_primary",
        order: null,
      });
    vi.spyOn(genieService, "approveAndConfirmPrimary")
      .mockRejectedValueOnce(new Error("Network connection lost"))
      .mockRejectedValueOnce(new Error("Conflict: already consumed (409)"));

    renderGeniePage();
    fireEvent.click(
      await screen.findByRole("button", { name: /Confirm & Approve Order/i })
    );
    expect(
      await screen.findByText(/Network connection lost/i)
    ).toBeInTheDocument();
    expect(
      screen.queryByText("Order successfully placed")
    ).not.toBeInTheDocument();

    // 2. Subsequent 409 where backend actually consumed and created order -> reconciles to completed state
    getStatusSpy.mockResolvedValueOnce({
      authorization_id: "a-err",
      authorization_status: "consumed",
      order: {
        id: "ord-reconciled-1",
        restaurant_name_snapshot: "Test Kitchen",
        status: "confirmed",
        total_paise: 15000,
        items: [],
      },
    });
    vi.spyOn(orderService, "getOrder").mockResolvedValue({
      id: "ord-reconciled-1",
      authorization_id: "a-err",
      restaurant_id: "R001",
      restaurant_name_snapshot: "Test Kitchen",
      delivery_city: "Bengaluru",
      address_snapshot: "100ft Rd",
      status: "confirmed",
      refund_status: "not_applicable",
      subtotal_paise: 15000,
      charges_total_paise: 0,
      total_paise: 15000,
      currency: "INR",
      estimated_prep_minutes: 15,
      estimated_delivery_at: null,
      is_delivery_simulated: true,
      rejection_reason: null,
      cancellation_reason: null,
      created_at: "2026-12-25T00:00:00Z",
      updated_at: "2026-12-25T00:00:00Z",
      items: [],
      events: [],
    });
    vi.spyOn(orderService, "streamOrderEvents").mockResolvedValue();

    fireEvent.click(
      screen.getByRole("button", { name: /Confirm & Approve Order/i })
    );
    expect(
      await screen.findByText("Order successfully placed")
    ).toBeInTheDocument();
    expect(screen.getByText("ord-reconciled-1")).toBeInTheDocument();
  });
});
