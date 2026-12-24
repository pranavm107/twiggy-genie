import "@testing-library/jest-dom/vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { GeniePage } from "@/features/genie/genie-page";
import { ApiError, apiRequest } from "@/services/api-client";
import { genieService } from "@/services/genie-service";

describe("GeniePage & ApiError extraction", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders Genie workspace and displays backend 403/409 error messages on approval failure", async () => {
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
    vi.spyOn(genieService, "getConversation").mockResolvedValue({
      id: "c1",
      title: "Dinner",
      status: "active",
      created_at: "2026-12-25T00:00:00Z",
      updated_at: "2026-12-25T00:00:00Z",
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
                  dish_name: "Dosa",
                  quantity: 1,
                  unit_price_paise: 30000,
                  line_total_paise: 30000,
                },
              ],
              subtotal_paise: 30000,
              estimated_total_paise: 30000,
              currency: "INR",
            },
            transaction_authorization: {
              authorization_id: "a1",
              authorization_status: "pending_primary",
              amount_paise: 30000,
              currency: "INR",
              delivery_city: "Bengaluru",
              address_snapshot: "100ft Rd",
              requires_secondary_confirmation: false,
              human_approval_required: true,
              approval_endpoint: "/api/v1/transactions/a1/approve",
              expires_at: "2026-12-25T01:00:00Z",
            },
          },
        },
      ],
    });
    vi.spyOn(genieService, "approveAndConfirmPrimary").mockRejectedValue(
      new ApiError(409, "Authorization has expired.", "AUTHORIZATION_EXPIRED")
    );

    render(
      <MemoryRouter>
        <GeniePage />
      </MemoryRouter>
    );

    expect(
      await screen.findByText(/Genie Food Companion/i)
    ).toBeInTheDocument();
    const approveBtn = await screen.findByRole("button", {
      name: /Confirm & Approve Order/i,
    });
    fireEvent.click(approveBtn);
    expect(
      await screen.findByText(/Authorization has expired\./i)
    ).toBeInTheDocument();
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
});
