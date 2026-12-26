import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Clock, ExternalLink, Radio } from "lucide-react";
import { Link } from "react-router-dom";
import {
  orderService,
  type OrderLifecycleEvent,
} from "@/services/order-service";

const TERMINAL_STATUSES = new Set(["delivered", "rejected", "cancelled"]);

const LIFECYCLE_STEPS = [
  "confirmed",
  "accepted",
  "preparing",
  "ready_for_pickup",
  "out_for_delivery",
  "delivered",
] as const;

const STATUS_RANK: Record<string, number> = {
  confirmed: 0,
  accepted: 1,
  preparing: 2,
  ready_for_pickup: 3,
  out_for_delivery: 4,
  delivered: 5,
  cancelled: 6,
  rejected: 6,
};

const STATUS_LABELS: Record<string, string> = {
  confirmed: "Order placed",
  accepted: "Accepted",
  preparing: "Preparing",
  ready_for_pickup: "Ready for pickup",
  out_for_delivery: "Out for delivery",
  delivered: "Delivered",
  cancelled: "Cancelled",
  rejected: "Rejected",
};

function formatEventTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function pickNewerStatus(a: string, b: string | null | undefined): string {
  if (!b) return a;
  const rankA = STATUS_RANK[a] ?? -1;
  const rankB = STATUS_RANK[b] ?? -1;
  return rankB > rankA ? b : a;
}

export function LiveOrderTracker({
  orderId,
  initialStatus = "confirmed",
}: {
  orderId: string;
  initialStatus?: string;
}) {
  const queryClient = useQueryClient();
  const [streamedEvents, setStreamedEvents] = useState<OrderLifecycleEvent[]>(
    []
  );
  const [streamError, setStreamError] = useState<string | null>(null);
  const seenIdsRef = useRef<Set<number>>(new Set());
  const lastEventIdRef = useRef<number | null>(null);
  const latestStatusRef = useRef<string>(initialStatus);

  const orderQuery = useQuery({
    queryKey: ["order", orderId],
    queryFn: () => orderService.getOrder(orderId),
    enabled: Boolean(orderId),
  });

  const mergedEvents = useMemo(() => {
    const byId = new Map<number, OrderLifecycleEvent>();
    for (const ev of orderQuery.data?.events ?? []) {
      byId.set(ev.id, ev);
    }
    for (const ev of streamedEvents) {
      if (!byId.has(ev.id)) {
        byId.set(ev.id, ev);
      }
    }
    return Array.from(byId.values()).sort((a, b) => a.id - b.id);
  }, [orderQuery.data?.events, streamedEvents]);

  const serverStatus = orderQuery.data?.status;
  const effectiveStatus = useMemo(() => {
    let status = initialStatus;
    if (serverStatus) {
      status = pickNewerStatus(status, serverStatus);
    }
    for (const ev of mergedEvents) {
      status = pickNewerStatus(status, ev.new_status);
    }
    return status;
  }, [initialStatus, serverStatus, mergedEvents]);

  const isTerminal = TERMINAL_STATUSES.has(effectiveStatus);

  useEffect(() => {
    for (const ev of mergedEvents) {
      seenIdsRef.current.add(ev.id);
      lastEventIdRef.current = Math.max(lastEventIdRef.current ?? 0, ev.id);
    }
    latestStatusRef.current = effectiveStatus;
  }, [mergedEvents, effectiveStatus]);

  useEffect(() => {
    if (!orderId || isTerminal || orderQuery.isError) {
      return;
    }

    const controller = new AbortController();
    void orderService.streamOrderEvents(
      orderId,
      controller.signal,
      (ev) => {
        if (typeof ev.id !== "number" || seenIdsRef.current.has(ev.id)) {
          return;
        }
        seenIdsRef.current.add(ev.id);
        lastEventIdRef.current = Math.max(lastEventIdRef.current ?? 0, ev.id);
        latestStatusRef.current = pickNewerStatus(
          latestStatusRef.current,
          ev.new_status
        );

        setStreamedEvents((prev) => {
          if (prev.some((existing) => existing.id === ev.id)) {
            return prev;
          }
          return [...prev, ev];
        });
        void queryClient.invalidateQueries({ queryKey: ["order", orderId] });
      },
      {
        lastEventId: lastEventIdRef.current,
        maxReconnects: 3,
        onReconnect: () => {
          void queryClient.invalidateQueries({ queryKey: ["order", orderId] });
        },
        onError: (err) => {
          setStreamError(err.message);
        },
        isTerminal: () => TERMINAL_STATUSES.has(latestStatusRef.current),
      }
    );

    return () => {
      controller.abort();
    };
  }, [orderId, isTerminal, orderQuery.isError, queryClient]);

  const order = orderQuery.data;
  const isSimulated = order?.is_delivery_simulated ?? true;
  const activeRank = STATUS_RANK[effectiveStatus] ?? 0;

  return (
    <div
      data-testid={`live-order-tracker-${orderId}`}
      className="mt-3 rounded-xl border border-oat bg-porcelain/70 p-3 text-xs text-espresso"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 font-semibold">
          <Radio
            className={`size-3.5 ${
              isTerminal ? "text-[#2E7D5B]" : "text-coral animate-pulse"
            }`}
          />
          <span>
            Live status: {STATUS_LABELS[effectiveStatus] ?? effectiveStatus}
          </span>
        </div>

        <div className="flex items-center gap-2">
          {isSimulated && (
            <span className="rounded-full bg-oat/70 px-2 py-0.5 text-[10px] font-medium text-espresso/75">
              Simulated delivery lifecycle
            </span>
          )}
          <Link
            to={`/orders/${orderId}`}
            className="inline-flex items-center gap-1 font-medium text-coral hover:underline"
          >
            Track order
            <ExternalLink className="size-3" />
          </Link>
        </div>
      </div>

      {!TERMINAL_STATUSES.has(effectiveStatus) ||
      effectiveStatus === "delivered" ? (
        <div className="mt-2.5 grid grid-cols-6 gap-1">
          {LIFECYCLE_STEPS.map((step, idx) => {
            const reached = activeRank >= idx;
            return (
              <div key={step} className="space-y-1">
                <div
                  className={`h-1.5 rounded-full ${
                    reached ? "bg-[#2E7D5B]" : "bg-oat"
                  }`}
                />
                <p
                  className={`truncate text-[10px] ${
                    reached ? "font-semibold text-espresso" : "text-espresso/45"
                  }`}
                >
                  {STATUS_LABELS[step]}
                </p>
              </div>
            );
          })}
        </div>
      ) : null}

      {order?.estimated_delivery_at && !isTerminal && (
        <p className="mt-2 flex items-center gap-1 text-[11px] text-espresso/70">
          <Clock className="size-3" />
          Estimated delivery: {formatEventTime(order.estimated_delivery_at)}
        </p>
      )}

      {mergedEvents.length > 0 && (
        <ul className="mt-2 space-y-1 border-t border-oat/70 pt-2">
          {mergedEvents.map((ev) => (
            <li
              key={ev.id}
              className="flex items-center justify-between gap-2 text-[11px]"
            >
              <span>
                {STATUS_LABELS[ev.new_status] ?? ev.new_status}
                {ev.reason ? ` (${ev.reason})` : ""}
              </span>
              <span className="text-espresso/55">
                {formatEventTime(ev.created_at)}
              </span>
            </li>
          ))}
        </ul>
      )}

      {(orderQuery.isError || streamError) && (
        <p className="mt-2 text-[11px] font-medium text-[#B83B32]">
          {streamError ?? "Could not load live order updates."}
        </p>
      )}
    </div>
  );
}
