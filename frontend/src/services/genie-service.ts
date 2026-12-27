import {
  API_BASE_URL,
  apiRequest,
  refreshAccessToken,
} from "@/services/api-client";
import { useAuthStore } from "@/stores/auth-store";

export interface ToolExecutionSummary {
  tool_name: string;
  status: "completed" | "failed" | "blocked";
  summary: string;
}

export interface OrderPreviewLine {
  dish_id: string;
  dish_name: string;
  quantity: number;
  unit_price_paise: number;
  line_total_paise: number;
}

export interface CompletedOrderItem {
  id: string;
  dish_id: string;
  dish_name_snapshot: string;
  quantity: number;
  unit_price_paise: number;
  line_total_paise: number;
}

export interface CompletedOrderSummary {
  id: string;
  authorization_id?: string;
  restaurant_id?: string;
  restaurant_name_snapshot?: string;
  delivery_city?: string;
  address_snapshot?: string;
  status: string;
  subtotal_paise?: number;
  charges_total_paise?: number;
  total_paise: number;
  currency?: string;
  items?: CompletedOrderItem[];
  created_at?: string;
}

export interface PreviewDataPayload {
  order_preview: {
    preview_id: string;
    restaurant: { id: string; name: string; city: string };
    items: OrderPreviewLine[];
    subtotal_paise: number;
    estimated_total_paise: number;
    currency: string;
  };
  transaction_authorization: {
    authorization_id: string;
    authorization_status: string;
    amount_paise: number;
    currency: string;
    delivery_city: string;
    address_snapshot: string;
    requires_secondary_confirmation: boolean;
    human_approval_required: boolean;
    approval_endpoint: string;
    expires_at: string;
    order?: CompletedOrderSummary | null;
  };
}

export interface ConversationMessage {
  id: string;
  conversation_id: string;
  role: "user" | "assistant";
  content: string;
  tool_events: ToolExecutionSummary[] | null;
  preview_data: PreviewDataPayload | null;
  is_fallback: boolean;
  created_at: string;
}

export interface ConversationSummary {
  id: string;
  title: string;
  status: string;
  created_at: string;
  updated_at: string;
}

export interface ConversationDetail extends ConversationSummary {
  messages: ConversationMessage[];
}

export interface ConversationListResponse {
  items: ConversationSummary[];
}

export interface TransactionApprovalResult {
  authorization_id: string;
  authorization_status: string;
  requires_secondary_confirmation?: boolean;
  expires_at?: string;
  consumed_at?: string | null;
  revoked_at?: string | null;
  confirmation_token?: string | null;
  secondary_confirmation_token?: string | null;
  order?: CompletedOrderSummary | null;
}

export const genieService = {
  listConversations: () =>
    apiRequest<ConversationListResponse>("/api/v1/conversations"),

  createConversation: (title?: string) =>
    apiRequest<ConversationSummary>("/api/v1/conversations", {
      method: "POST",
      body: JSON.stringify(title ? { title } : {}),
    }),

  getConversation: (conversationId: string) =>
    apiRequest<ConversationDetail>(`/api/v1/conversations/${conversationId}`),

  deleteConversation: (conversationId: string) =>
    apiRequest<{ status: string }>(`/api/v1/conversations/${conversationId}`, {
      method: "DELETE",
    }),

  getTransactionStatus: (authorizationId: string) =>
    apiRequest<TransactionApprovalResult>(
      `/api/v1/transactions/${authorizationId}`
    ),

  /**
   * Direct authenticated human-approval flow against TrustLedger.
   * Approval tokens are kept strictly inside this local call and never stored in chat state.
   */
  approveAndConfirmPrimary: async (
    authorizationId: string
  ): Promise<TransactionApprovalResult> => {
    const approved = await apiRequest<TransactionApprovalResult>(
      `/api/v1/transactions/${authorizationId}/approve`,
      { method: "POST" }
    );
    if (!approved.confirmation_token) {
      throw new Error("Approval did not issue a confirmation token.");
    }
    return apiRequest<TransactionApprovalResult>(
      `/api/v1/transactions/${authorizationId}/confirm`,
      {
        method: "POST",
        body: JSON.stringify({
          confirmation_token: approved.confirmation_token,
        }),
      }
    );
  },

  approveAndConfirmSecondary: async (
    authorizationId: string
  ): Promise<TransactionApprovalResult> => {
    const approved = await apiRequest<TransactionApprovalResult>(
      `/api/v1/transactions/${authorizationId}/approve`,
      { method: "POST" }
    );
    if (!approved.secondary_confirmation_token) {
      throw new Error("Secondary approval did not issue a secondary token.");
    }
    return apiRequest<TransactionApprovalResult>(
      `/api/v1/transactions/${authorizationId}/confirm-secondary`,
      {
        method: "POST",
        body: JSON.stringify({
          secondary_confirmation_token: approved.secondary_confirmation_token,
        }),
      }
    );
  },

  streamMessage: async (
    conversationId: string,
    content: string,
    onEvent: (event: string, data: Record<string, unknown>) => void
  ): Promise<void> => {
    let token = useAuthStore.getState().accessToken;
    if (!token) {
      token = await refreshAccessToken();
    }
    const doFetch = (bearer: string | null) =>
      fetch(`${API_BASE_URL}/api/v1/conversations/${conversationId}/stream`, {
        method: "POST",
        credentials: "include",
        headers: {
          "Content-Type": "application/json",
          ...(bearer ? { Authorization: `Bearer ${bearer}` } : {}),
        },
        body: JSON.stringify({ content }),
      });

    let resp = await doFetch(token);
    if (resp.status === 401) {
      const refreshed = await refreshAccessToken();
      if (refreshed) {
        resp = await doFetch(refreshed);
      }
    }
    if (!resp.ok || !resp.body) {
      throw new Error(`Genie stream failed (${resp.status}).`);
    }

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const blocks = buffer.split("\n\n");
      buffer = blocks.pop() ?? "";
      for (const block of blocks) {
        const lines = block.split("\n");
        let evName = "message";
        let dataLine = "{}";
        for (const line of lines) {
          if (line.startsWith("event:")) evName = line.slice(6).trim();
          if (line.startsWith("data:")) dataLine = line.slice(5).trim();
        }
        try {
          onEvent(evName, JSON.parse(dataLine) as Record<string, unknown>);
        } catch {
          // Ignore malformed keepalive lines
        }
      }
    }
  },
};

