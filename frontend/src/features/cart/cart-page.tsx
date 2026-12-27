import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Minus, Plus, ShieldCheck, Trash2 } from "lucide-react";
import { Link } from "react-router-dom";
import { Footer } from "@/components/layout/footer";
import { Navbar } from "@/components/navigation/navbar";
import { Button } from "@/components/ui/button";
import { CardSkeleton, EmptyState } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/use-toast";
import { formatInrFromPaise } from "@/lib/utils";
import {
  cartService,
  type CartItemResponse,
  type OrderPreviewResponse,
  type TransactionAuthorizationResponse,
} from "@/services/cart-service";
import { genieService } from "@/services/genie-service";

function getCartItemUnitPricePaise(item: CartItemResponse): number | null {
  const candidate =
    item.current_unit_price_paise ??
    item.unit_price_paise_snapshot ??
    item.unit_price_paise;
  return typeof candidate === "number" && Number.isFinite(candidate)
    ? candidate
    : null;
}

function getPreviewChargesTotalPaise(
  preview: OrderPreviewResponse
): number | null {
  if (Array.isArray(preview.charges)) {
    let total = 0;
    for (const charge of preview.charges) {
      if (
        typeof charge.amount_paise !== "number" ||
        !Number.isFinite(charge.amount_paise)
      ) {
        return null;
      }
      total += charge.amount_paise;
    }
    return total;
  }
  if (
    typeof preview.charges_total_paise === "number" &&
    Number.isFinite(preview.charges_total_paise)
  ) {
    return preview.charges_total_paise;
  }
  return null;
}

export function CartPage() {
  const queryClient = useQueryClient();
  const { showToast } = useToast();
  const [preview, setPreview] = useState<OrderPreviewResponse | null>(null);
  const [txAuth, setTxAuth] = useState<TransactionAuthorizationResponse | null>(
    null
  );
  const [busy, setBusy] = useState(false);

  const cartQuery = useQuery({
    queryKey: ["cart"],
    queryFn: () => cartService.getCart(),
  });

  async function refreshCart() {
    setPreview(null);
    setTxAuth(null);
    await queryClient.invalidateQueries({ queryKey: ["cart"] });
  }

  async function handleQty(itemId: string, newQty: number, version: number) {
    setBusy(true);
    try {
      if (newQty <= 0) {
        await cartService.removeItem(itemId);
      } else {
        await cartService.updateItem(itemId, newQty, version);
      }
      await refreshCart();
    } catch (err) {
      showToast(err instanceof Error ? err.message : "Update failed.", "error");
    } finally {
      setBusy(false);
    }
  }

  async function handleClear() {
    setBusy(true);
    try {
      await cartService.clearCart();
      await refreshCart();
      showToast("Cart cleared.", "info");
    } catch (err) {
      showToast(err instanceof Error ? err.message : "Failed to clear cart.", "error");
    } finally {
      setBusy(false);
    }
  }

  async function handleGeneratePreview() {
    setBusy(true);
    try {
      const p = await cartService.generatePreview();
      const auth = await cartService.createTransactionAuthorization(p.preview_id);
      setPreview(p);
      setTxAuth(auth);
    } catch (err) {
      showToast(
        err instanceof Error ? err.message : "Could not generate preview.",
        "error"
      );
    } finally {
      setBusy(false);
    }
  }

  async function handlePrimaryConfirm() {
    if (!txAuth) return;
    setBusy(true);
    try {
      const res = await genieService.approveAndConfirmPrimary(
        txAuth.authorization_id
      );
      setTxAuth({ ...txAuth, ...res });
      if (res.authorization_status === "consumed") {
        showToast("Order placed and confirmed by TrustLedger!", "success");
        await Promise.all([
          queryClient.invalidateQueries({ queryKey: ["cart"] }),
          queryClient.invalidateQueries({ queryKey: ["orders"] }),
        ]);
      }
    } catch (err) {
      showToast(
        err instanceof Error ? err.message : "Confirmation failed.",
        "error"
      );
    } finally {
      setBusy(false);
    }
  }

  async function handleSecondaryConfirm() {
    if (!txAuth) return;
    setBusy(true);
    try {
      const res = await genieService.approveAndConfirmSecondary(
        txAuth.authorization_id
      );
      setTxAuth({ ...txAuth, ...res });
      if (res.authorization_status === "consumed") {
        showToast("High-value order confirmed by TrustLedger!", "success");
        await Promise.all([
          queryClient.invalidateQueries({ queryKey: ["cart"] }),
          queryClient.invalidateQueries({ queryKey: ["orders"] }),
        ]);
      }
    } catch (err) {
      showToast(
        err instanceof Error ? err.message : "Secondary confirmation failed.",
        "error"
      );
    } finally {
      setBusy(false);
    }
  }

  const cart = cartQuery.data;

  return (
    <div className="min-h-screen bg-porcelain text-espresso">
      <Navbar />
      <main className="container py-10">
        <h1 className="font-display text-4xl sm:text-5xl">
          Your Cart & Checkout
        </h1>

        <div className="mt-8">
          {cartQuery.isLoading ? (
            <CardSkeleton count={2} />
          ) : cartQuery.isError ? (
            <EmptyState
              title="Could not load cart"
              description="Please check your session or try again."
            />
          ) : !cart || !cart.items.length ? (
            <div className="space-y-6">
              {txAuth?.order && (
                <div className="rounded-[24px] border border-[#2E7D5B]/25 bg-[#2E7D5B]/10 p-6 text-espresso">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2 text-base font-bold text-[#2E7D5B]">
                      <CheckCircle2 className="size-5" />
                      <span>Order successfully placed</span>
                    </div>
                    <span className="rounded-full bg-[#2E7D5B] px-3 py-0.5 text-xs font-semibold text-white">
                      Confirmed
                    </span>
                  </div>
                  <p className="mt-2 text-sm">
                    Order reference:{" "}
                    <span className="font-mono font-semibold">
                      {txAuth.order.id}
                    </span>{" "}
                    · {formatInrFromPaise(txAuth.order.total_paise)}
                  </p>
                  <p className="mt-1 text-xs text-espresso/75">
                    Payment status: Not applicable to this simulated checkout.
                    Delivery progress is simulated.
                  </p>
                  <div className="mt-4 flex flex-wrap gap-3">
                    <Link to={`/orders/${txAuth.order.id}`}>
                      <Button variant="outline">View order</Button>
                    </Link>
                    <Link to={`/orders/${txAuth.order.id}`}>
                      <Button>Track order</Button>
                    </Link>
                  </div>
                </div>
              )}
              <EmptyState
                title="Your cart is empty"
                description="Explore restaurants or ask Genie to recommend safe dishes."
                action={
                  <div className="flex justify-center gap-3">
                    <Link to="/discover">
                      <Button>Browse restaurants</Button>
                    </Link>
                    <Link to="/genie">
                      <Button variant="outline">Ask Genie</Button>
                    </Link>
                  </div>
                }
              />
            </div>
          ) : (
            <div className="grid gap-8 lg:grid-cols-[1fr_420px]">
              <section className="space-y-4 rounded-[24px] border border-oat bg-[#FFFCF7] p-6">
                <div className="flex items-center justify-between border-b border-oat pb-4">
                  <div>
                    <h2 className="font-display text-2xl">
                      {cart.restaurant?.name ??
                        cart.restaurant_name ??
                        "Selected Restaurant"}
                    </h2>
                    <p className="text-xs text-espresso/60">
                      Cart v{cart.cart_version}
                      {cart.restaurant?.city ? ` · ${cart.restaurant.city}` : ""}
                    </p>
                  </div>
                  <Button
                    variant="ghost"
                    disabled={busy}
                    onClick={handleClear}
                  >
                    <Trash2 className="mr-1.5 size-4" />
                    Clear cart
                  </Button>
                </div>

                {cart.items.map((item) => (
                  <div
                    key={item.id}
                    className="flex flex-wrap items-center justify-between gap-4 border-b border-oat/60 pb-4"
                  >
                    <div>
                      <p className="font-semibold">{item.dish_name}</p>
                      <p className="text-xs text-espresso/65">
                        {formatInrFromPaise(getCartItemUnitPricePaise(item))}{" "}
                        each · {item.availability_status} ·{" "}
                        {item.allergen_metadata_status}
                      </p>
                    </div>
                    <div className="flex items-center gap-3">
                      <div className="flex items-center rounded-full border border-oat bg-porcelain">
                        <button
                          type="button"
                          aria-label={`Decrease ${item.dish_name}`}
                          disabled={busy}
                          onClick={() =>
                            void handleQty(
                              item.id,
                              item.quantity - 1,
                              cart.cart_version
                            )
                          }
                          className="p-2 hover:text-coral"
                        >
                          <Minus className="size-3.5" />
                        </button>
                        <span className="px-3 text-sm font-semibold">
                          {item.quantity}
                        </span>
                        <button
                          type="button"
                          aria-label={`Increase ${item.dish_name}`}
                          disabled={busy}
                          onClick={() =>
                            void handleQty(
                              item.id,
                              item.quantity + 1,
                              cart.cart_version
                            )
                          }
                          className="p-2 hover:text-coral"
                        >
                          <Plus className="size-3.5" />
                        </button>
                      </div>
                      <span className="w-24 text-right text-sm font-bold">
                        {formatInrFromPaise(item.line_total_paise)}
                      </span>
                    </div>
                  </div>
                ))}

                <div className="flex items-center justify-between pt-2 text-base font-bold">
                  <span>Server Subtotal</span>
                  <span>{formatInrFromPaise(cart.subtotal_paise)}</span>
                </div>
              </section>

              <aside className="rounded-[24px] border border-oat bg-[#FFFCF7] p-6">
                <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-wide text-[#2E7D5B]">
                  <ShieldCheck className="size-4" />
                  TrustLedger Checkout
                </div>
                <p className="mt-2 text-xs text-espresso/70">
                  Generate a server-validated preview before approving your
                  order. Orders above ₹2,000 require secondary confirmation.
                </p>

                {!preview || !txAuth ? (
                  <Button
                    className="mt-5 w-full"
                    disabled={busy}
                    onClick={handleGeneratePreview}
                  >
                    {busy ? "Validating..." : "Generate Order Preview"}
                  </Button>
                ) : (
                  <div className="mt-5 space-y-3 border-t border-oat pt-4 text-sm">
                    <p className="text-xs text-espresso/70">
                      Deliver to: <strong>{txAuth.address_snapshot}</strong> (
                      {txAuth.delivery_city})
                    </p>
                    <div className="flex justify-between text-xs">
                      <span>Subtotal</span>
                      <span>{formatInrFromPaise(preview.subtotal_paise)}</span>
                    </div>
                    <div className="flex justify-between text-xs">
                      <span>Charges</span>
                      <span>
                        {formatInrFromPaise(getPreviewChargesTotalPaise(preview))}
                      </span>
                    </div>
                    <div className="flex justify-between font-bold">
                      <span>Authoritative Total</span>
                      <span>{formatInrFromPaise(txAuth.amount_paise)}</span>
                    </div>
                    <p className="text-[11px] text-espresso/55">
                      Authorization status: {txAuth.authorization_status}
                    </p>

                    {txAuth.order ? (
                      <div className="space-y-3 rounded-2xl bg-[#2E7D5B]/10 p-3 text-xs text-[#2E7D5B]">
                        <div className="flex items-center gap-2 font-semibold">
                          <CheckCircle2 className="size-4" />
                          Order confirmed!
                        </div>
                        <Link to={`/orders/${txAuth.order.id}`}>
                          <Button className="w-full" variant="outline">
                            Track order
                          </Button>
                        </Link>
                      </div>
                    ) : txAuth.authorization_status === "pending_secondary" ? (
                      <Button
                        className="w-full"
                        disabled={busy}
                        onClick={handleSecondaryConfirm}
                      >
                        {busy
                          ? "Authorizing..."
                          : "Approve Secondary Confirmation (> ₹2,000)"}
                      </Button>
                    ) : (
                      <Button
                        className="w-full"
                        disabled={busy}
                        onClick={handlePrimaryConfirm}
                      >
                        {busy ? "Authorizing..." : "Confirm & Approve Order"}
                      </Button>
                    )}
                  </div>
                )}
              </aside>
            </div>
          )}
        </div>
      </main>
      <Footer />
    </div>
  );
}
