import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Clock, ShieldCheck } from "lucide-react";
import { Link, useParams } from "react-router-dom";
import { Footer } from "@/components/layout/footer";
import { Navbar } from "@/components/navigation/navbar";
import { Button } from "@/components/ui/button";
import { CardSkeleton, EmptyState } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/use-toast";
import { orderService } from "@/services/order-service";

const TERMINAL = new Set(["delivered", "rejected", "cancelled"]);

export function OrderDetailPage() {
  const { orderId = "" } = useParams();
  const queryClient = useQueryClient();
  const { showToast } = useToast();
  const [reason, setReason] = useState("");
  const [cancelling, setCancelling] = useState(false);

  const orderQuery = useQuery({
    queryKey: ["order", orderId],
    queryFn: () => orderService.getOrder(orderId),
    enabled: Boolean(orderId),
  });

  const orderStatus = orderQuery.data?.status;

  useEffect(() => {
    if (!orderId || !orderStatus || TERMINAL.has(orderStatus)) {
      return;
    }
    const controller = new AbortController();
    void orderService.streamOrderEvents(orderId, controller.signal, () => {
      void queryClient.invalidateQueries({ queryKey: ["order", orderId] });
    });
    return () => controller.abort();
  }, [orderId, orderStatus, queryClient]);

  async function handleCancel(e: React.FormEvent) {
    e.preventDefault();
    if (!reason.trim()) return;
    setCancelling(true);
    try {
      await orderService.cancelOrder(orderId, reason.trim());
      await queryClient.invalidateQueries({ queryKey: ["order", orderId] });
      showToast("Order cancelled.", "info");
      setReason("");
    } catch (err) {
      showToast(
        err instanceof Error ? err.message : "Could not cancel order.",
        "error"
      );
    } finally {
      setCancelling(false);
    }
  }

  const order = orderQuery.data;
  const canCancel =
    order && (order.status === "confirmed" || order.status === "accepted");

  return (
    <div className="min-h-screen bg-porcelain text-espresso">
      <Navbar />
      <main className="container py-10">
        {orderQuery.isLoading ? (
          <CardSkeleton count={2} />
        ) : orderQuery.isError || !order ? (
          <EmptyState
            title="Order not found"
            description="Could not load this order."
            action={
              <Link to="/orders">
                <Button variant="outline">Back to Orders</Button>
              </Link>
            }
          />
        ) : (
          <div className="grid gap-8 lg:grid-cols-[1fr_380px]">
            <section className="space-y-6 rounded-[24px] border border-oat bg-[#FFFCF7] p-6">
              <div className="flex flex-wrap items-start justify-between gap-4 border-b border-oat pb-4">
                <div>
                  <h1 className="font-display text-3xl">
                    {order.restaurant_name_snapshot}
                  </h1>
                  <p className="mt-1 text-xs text-espresso/65">
                    Deliver to: {order.address_snapshot} ({order.delivery_city})
                  </p>
                </div>
                <span className="rounded-full bg-oat/80 px-3 py-1 text-xs font-bold capitalize">
                  {order.status.replace(/_/g, " ")}
                </span>
              </div>

              {order.estimated_delivery_at && (
                <div className="flex items-center gap-2 rounded-xl bg-porcelain px-4 py-2.5 text-xs">
                  <Clock className="size-4 text-coral" />
                  <span>
                    Simulated ETA:{" "}
                    <strong>
                      {new Date(order.estimated_delivery_at).toLocaleTimeString()}
                    </strong>{" "}
                    (no live GPS courier tracking)
                  </span>
                </div>
              )}

              <div>
                <h2 className="font-display text-xl">Items (Historical Snapshot)</h2>
                <ul className="mt-3 space-y-2 border-b border-oat pb-4 text-sm">
                  {order.items.map((item) => (
                    <li key={item.id} className="flex justify-between">
                      <span>
                        {item.dish_name_snapshot} × {item.quantity}
                      </span>
                      <span className="font-semibold">
                        ₹{(item.line_total_paise / 100).toFixed(2)}
                      </span>
                    </li>
                  ))}
                </ul>
                <div className="mt-3 flex justify-between text-base font-bold">
                  <span>Total Paid / Authorized</span>
                  <span>₹{(order.total_paise / 100).toFixed(2)}</span>
                </div>
                {order.refund_status !== "not_applicable" && (
                  <p className="mt-2 text-xs font-semibold text-espresso/75">
                    Refund workflow status: {order.refund_status}
                  </p>
                )}
              </div>

              {canCancel && (
                <form
                  onSubmit={handleCancel}
                  className="space-y-3 rounded-2xl border border-oat bg-porcelain p-4"
                >
                  <p className="text-xs font-bold uppercase tracking-wide">
                    Cancel Order
                  </p>
                  <input
                    type="text"
                    required
                    minLength={3}
                    value={reason}
                    onChange={(e) => setReason(e.target.value)}
                    placeholder="Reason for cancellation (required)..."
                    className="w-full rounded-xl border border-oat bg-[#FFFCF7] px-3 py-2 text-sm outline-none focus:border-coral"
                  />
                  <Button variant="outline" disabled={cancelling} type="submit">
                    {cancelling ? "Cancelling..." : "Cancel Order"}
                  </Button>
                </form>
              )}
            </section>

            <aside className="rounded-[24px] border border-oat bg-[#FFFCF7] p-6">
              <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-wide text-[#2E7D5B]">
                <ShieldCheck className="size-4" />
                Lifecycle Timeline
              </div>
              <ol className="mt-4 space-y-4 border-l-2 border-oat pl-4">
                {order.events.map((ev) => (
                  <li key={ev.id} className="text-xs">
                    <p className="font-bold text-espresso">{ev.event_type}</p>
                    <p className="text-espresso/65">
                      {new Date(ev.created_at).toLocaleString()}
                    </p>
                    {ev.reason && (
                      <p className="mt-0.5 text-espresso/75">
                        Reason: {ev.reason}
                      </p>
                    )}
                  </li>
                ))}
              </ol>
            </aside>
          </div>
        )}
      </main>
      <Footer />
    </div>
  );
}
