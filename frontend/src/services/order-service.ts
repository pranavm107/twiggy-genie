import {
  API_BASE_URL,
  apiRequest,
  refreshAccessToken,
} from "@/services/api-client";
import type { PaginationMeta } from "@/services/discovery-service";
import { useAuthStore } from "@/stores/auth-store";

export interface OrderItemResponse {
  id: string;
  dish_id: string;
  dish_name_snapshot: string;
  quantity: number;
  unit_price_paise: number;
  line_total_paise: number;
}

export interface OrderLifecycleEvent {
  id: number;
  order_id: string;
  event_type: string;
  previous_status: string | null;
  new_status: string;
  reason: string | null;
  created_at: string;
}

export interface OrderDetailResponse {
  id: string;
  authorization_id: string;
  restaurant_id: string;
  restaurant_name_snapshot: string;
  delivery_city: string;
  address_snapshot: string;
  status: string;
  refund_status: string;
  subtotal_paise: number;
  charges_total_paise: number;
  total_paise: number;
  currency: string;
  estimated_prep_minutes: number | null;
  estimated_delivery_at: string | null;
  is_delivery_simulated: boolean;
  rejection_reason: string | null;
  cancellation_reason: string | null;
  created_at: string;
  updated_at: string;
  items: OrderItemResponse[];
  events: OrderLifecycleEvent[];
}

export interface OrderListResponse {
  items: OrderDetailResponse[];
  pagination: PaginationMeta;
}

export interface StreamOrderEventsOptions {
  lastEventId?: number | null;
  maxReconnects?: number;
  baseDelayMs?: number;
  onError?: (err: { status?: number; message: string }) => void;
  onReconnect?: (attempt: number) => void;
  isTerminal?: () => boolean;
}

function sleepAbortable(ms: number, signal: AbortSignal): Promise<void> {
  if (ms <= 0 || signal.aborted) return Promise.resolve();
  return new Promise((resolve) => {
    const timer = setTimeout(() => {
      signal.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      clearTimeout(timer);
      resolve();
    };
    signal.addEventListener("abort", onAbort, { once: true });
  });
}

export const orderService = {
  listOrders: (page = 1, statusFilter?: string) => {
    const qs = new URLSearchParams({ page: String(page), page_size: "20" });
    if (statusFilter) qs.set("status", statusFilter);
    return apiRequest<OrderListResponse>(`/api/v1/orders?${qs.toString()}`);
  },

  getOrder: (orderId: string) =>
    apiRequest<OrderDetailResponse>(`/api/v1/orders/${orderId}`),

  cancelOrder: (orderId: string, reason: string) =>
    apiRequest<OrderDetailResponse>(`/api/v1/orders/${orderId}/cancel`, {
      method: "POST",
      body: JSON.stringify({ reason }),
    }),

  streamOrderEvents: async (
    orderId: string,
    signal: AbortSignal,
    onEvent: (ev: OrderLifecycleEvent) => void,
    options?: StreamOrderEventsOptions
  ): Promise<void> => {
    const maxReconnects = options?.maxReconnects ?? 3;
    const baseDelayMs = options?.baseDelayMs ?? 1000;
    let lastEventId = options?.lastEventId ?? null;

    for (let attempt = 0; attempt <= maxReconnects; attempt += 1) {
      if (signal.aborted || options?.isTerminal?.()) {
        return;
      }

      if (attempt > 0) {
        const delayMs = Math.min(baseDelayMs * 2 ** (attempt - 1), 10000);
        await sleepAbortable(delayMs, signal);
        if (signal.aborted || options?.isTerminal?.()) {
          return;
        }
        options?.onReconnect?.(attempt);
      }

      let token = useAuthStore.getState().accessToken;
      if (!token) {
        token = await refreshAccessToken();
      }
      const doFetch = (bearer: string | null) => {
        const headers: Record<string, string> = {};
        if (bearer) {
          headers.Authorization = `Bearer ${bearer}`;
        }
        if (lastEventId !== null && lastEventId > 0) {
          headers["Last-Event-ID"] = String(lastEventId);
        }
        return fetch(`${API_BASE_URL}/api/v1/orders/${orderId}/stream`, {
          method: "GET",
          credentials: "include",
          signal,
          headers,
        });
      };

      let resp: Response;
      try {
        resp = await doFetch(token);
      } catch {
        if (signal.aborted) return;
        if (attempt === maxReconnects) {
          options?.onError?.({ message: "Live order stream disconnected." });
        }
        continue;
      }

      if (resp.status === 401) {
        const refreshed = await refreshAccessToken();
        if (refreshed) {
          try {
            resp = await doFetch(refreshed);
          } catch {
            if (signal.aborted) return;
            if (attempt === maxReconnects) {
              options?.onError?.({ message: "Live order stream disconnected." });
            }
            continue;
          }
        }
      }

      if (resp.status === 401 || resp.status === 403 || resp.status === 404) {
        options?.onError?.({
          status: resp.status,
          message:
            resp.status === 404
              ? "Order not found."
              : "Not authorized to track this order.",
        });
        return;
      }

      if (!resp.ok || !resp.body) {
        if (attempt === maxReconnects) {
          options?.onError?.({
            status: resp.status,
            message: `Order stream error (${resp.status}).`,
          });
        }
        continue;
      }

      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      try {
        while (true) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const blocks = buffer.split("\n\n");
          buffer = blocks.pop() ?? "";
          for (const block of blocks) {
            let blockId: number | null = null;
            for (const line of block.split("\n")) {
              if (line.startsWith("id:")) {
                const parsed = Number(line.slice(3).trim());
                if (Number.isInteger(parsed) && parsed > 0) {
                  blockId = parsed;
                  lastEventId = Math.max(lastEventId ?? 0, parsed);
                }
              } else if (line.startsWith("data:")) {
                try {
                  const ev = JSON.parse(
                    line.slice(5).trim()
                  ) as OrderLifecycleEvent;
                  const evId = typeof ev.id === "number" ? ev.id : blockId;
                  if (evId !== null && evId > 0) {
                    lastEventId = Math.max(lastEventId ?? 0, evId);
                  }
                  onEvent(ev);
                } catch {
                  // ignore heartbeat/invalid line
                }
              }
            }
          }
        }
      } catch {
        if (signal.aborted) return;
      }

      if (signal.aborted || options?.isTerminal?.()) {
        return;
      }
      if (attempt === maxReconnects) {
        options?.onError?.({ message: "Live order stream ended." });
      }
    }
  },
};

