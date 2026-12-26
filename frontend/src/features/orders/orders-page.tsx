import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { Footer } from "@/components/layout/footer";
import { Navbar } from "@/components/navigation/navbar";
import { Button } from "@/components/ui/button";
import { CardSkeleton, EmptyState } from "@/components/ui/skeleton";
import { orderService } from "@/services/order-service";

export function OrdersPage() {
  const [page, setPage] = useState(1);
  const [statusFilter, setStatusFilter] = useState("");

  const ordersQuery = useQuery({
    queryKey: ["orders", page, statusFilter],
    queryFn: () => orderService.listOrders(page, statusFilter || undefined),
  });

  const pagination = ordersQuery.data?.pagination;

  return (
    <div className="min-h-screen bg-porcelain text-espresso">
      <Navbar />
      <main className="container py-10">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <h1 className="font-display text-4xl sm:text-5xl">Your Orders</h1>
            <p className="mt-2 text-sm text-espresso/70">
              Historical order snapshots and live lifecycle tracking.
            </p>
          </div>
          <select
            aria-label="Filter by order status"
            value={statusFilter}
            onChange={(e) => {
              setStatusFilter(e.target.value);
              setPage(1);
            }}
            className="rounded-xl border border-oat bg-[#FFFCF7] px-3 py-2 text-sm outline-none focus:border-coral"
          >
            <option value="">All statuses</option>
            <option value="confirmed">Confirmed</option>
            <option value="accepted">Accepted</option>
            <option value="preparing">Preparing</option>
            <option value="ready_for_pickup">Ready for pickup</option>
            <option value="out_for_delivery">Out for delivery</option>
            <option value="delivered">Delivered</option>
            <option value="cancelled">Cancelled</option>
            <option value="rejected">Rejected</option>
          </select>
        </div>

        <section className="mt-8">
          {ordersQuery.isLoading ? (
            <CardSkeleton count={3} />
          ) : ordersQuery.isError ? (
            <EmptyState
              title="Could not load orders"
              description="Please try again."
            />
          ) : !ordersQuery.data?.items.length ? (
            <EmptyState
              title="No orders yet"
              description="Place a TrustLedger-approved order from your cart or Genie."
              action={
                <Link to="/discover">
                  <Button>Browse restaurants</Button>
                </Link>
              }
            />
          ) : (
            <>
              <div className="space-y-4">
                {ordersQuery.data.items.map((o) => (
                  <Link
                    key={o.id}
                    to={`/orders/${o.id}`}
                    className="flex flex-wrap items-center justify-between gap-4 rounded-[20px] border border-oat bg-[#FFFCF7] p-5 transition hover:border-coral"
                  >
                    <div>
                      <h2 className="font-display text-2xl">
                        {o.restaurant_name_snapshot}
                      </h2>
                      <p className="mt-1 text-xs text-espresso/65">
                        Order {o.id.slice(0, 8)}… · {o.items.length} item(s) ·{" "}
                        {new Date(o.created_at).toLocaleString()}
                      </p>
                    </div>
                    <div className="flex items-center gap-3">
                      <span className="rounded-full bg-oat/70 px-3 py-1 text-xs font-semibold capitalize">
                        {o.status.replace(/_/g, " ")}
                      </span>
                      <span className="text-sm font-bold">
                        ₹{(o.total_paise / 100).toFixed(2)}
                      </span>
                    </div>
                  </Link>
                ))}
              </div>

              {pagination && pagination.total_pages > 1 && (
                <div className="mt-8 flex items-center justify-center gap-3">
                  <Button
                    variant="outline"
                    disabled={page <= 1}
                    onClick={() => setPage((p) => Math.max(1, p - 1))}
                  >
                    Previous
                  </Button>
                  <span className="text-xs font-semibold">
                    Page {pagination.page} of {pagination.total_pages}
                  </span>
                  <Button
                    variant="outline"
                    disabled={page >= pagination.total_pages}
                    onClick={() => setPage((p) => p + 1)}
                  >
                    Next
                  </Button>
                </div>
              )}
            </>
          )}
        </section>
      </main>
      <Footer />
    </div>
  );
}

