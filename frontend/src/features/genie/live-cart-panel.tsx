import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Minus, Plus, RefreshCw, ShoppingBag, Trash2 } from "lucide-react";
import { Link } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { formatInrFromPaise } from "@/lib/utils";
import { cartService, type CartItemResponse } from "@/services/cart-service";

function getUnitPricePaise(item: CartItemResponse): number | null {
  const candidate =
    item.current_unit_price_paise ??
    item.unit_price_paise_snapshot ??
    item.unit_price_paise;
  return typeof candidate === "number" && Number.isFinite(candidate)
    ? candidate
    : null;
}

interface LiveCartPanelProps {
  onRequestPreview?: () => void;
  isChatBusy?: boolean;
}

export function LiveCartPanel({
  onRequestPreview,
  isChatBusy = false,
}: LiveCartPanelProps) {
  const queryClient = useQueryClient();
  const [busyItemId, setBusyItemId] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const cartQuery = useQuery({
    queryKey: ["cart"],
    queryFn: () => cartService.getCart(),
  });

  const cart = cartQuery.data;

  async function handleQuantityChange(
    itemId: string,
    newQty: number,
    cartVersion: number
  ) {
    if (busyItemId) return;
    setBusyItemId(itemId);
    setActionError(null);
    try {
      if (newQty <= 0) {
        await cartService.removeItem(itemId);
      } else {
        await cartService.updateItem(itemId, newQty, cartVersion);
      }
      await queryClient.invalidateQueries({ queryKey: ["cart"] });
    } catch (err) {
      setActionError(
        err instanceof Error ? err.message : "Could not update cart item."
      );
    } finally {
      setBusyItemId(null);
    }
  }

  async function handleRemove(itemId: string) {
    if (busyItemId) return;
    setBusyItemId(itemId);
    setActionError(null);
    try {
      await cartService.removeItem(itemId);
      await queryClient.invalidateQueries({ queryKey: ["cart"] });
    } catch (err) {
      setActionError(
        err instanceof Error ? err.message : "Could not remove cart item."
      );
    } finally {
      setBusyItemId(null);
    }
  }

  return (
    <aside
      aria-label="Live Cart"
      className="flex flex-col rounded-[20px] border border-oat bg-[#FFFCF7] p-4"
    >
      <div className="flex items-center justify-between gap-2 border-b border-oat pb-3">
        <div className="flex items-center gap-2">
          <ShoppingBag className="size-4 text-coral" />
          <h2 className="font-display text-lg text-espresso">Live Cart</h2>
        </div>
        {cart && (
          <span className="rounded-full bg-oat/70 px-2 py-0.5 text-[11px] font-medium text-espresso/75">
            v{cart.cart_version}
          </span>
        )}
      </div>

      {cartQuery.isLoading ? (
        <div className="py-6 text-xs text-espresso/60">Loading live cart...</div>
      ) : cartQuery.isError ? (
        <div className="space-y-3 py-4">
          <p className="text-xs font-medium text-[#B83B32]">
            {cartQuery.error instanceof Error
              ? cartQuery.error.message
              : "Could not load cart."}
          </p>
          <Button
            type="button"
            variant="outline"
            onClick={() => void cartQuery.refetch()}
          >
            <RefreshCw className="mr-1.5 size-3.5" />
            Retry
          </Button>
        </div>
      ) : !cart || cart.items.length === 0 ? (
        <div className="space-y-2 py-6 text-xs text-espresso/65">
          <p className="font-medium text-espresso">Your cart is empty</p>
          <p>
            Ask Genie to search restaurants and add dishes, or browse{" "}
            <Link to="/discover" className="font-semibold text-coral underline">
              Discover
            </Link>
            .
          </p>
        </div>
      ) : (
        <div className="mt-3 flex flex-1 flex-col justify-between gap-4">
          <div className="space-y-3">
            {(cart.restaurant_name || cart.restaurant?.name) && (
              <p className="text-xs font-semibold text-espresso">
                {cart.restaurant_name ?? cart.restaurant?.name}
              </p>
            )}

            <ul className="space-y-2.5 divide-y divide-oat/60">
              {cart.items.map((item) => {
                const isItemBusy = busyItemId === item.id;
                const unitPrice = getUnitPricePaise(item);
                return (
                  <li key={item.id} className="pt-2.5 first:pt-0">
                    <div className="flex items-start justify-between gap-2 text-xs">
                      <div className="min-w-0 flex-1">
                        <p className="truncate font-medium text-espresso">
                          {item.dish_name}
                        </p>
                        <p className="text-[11px] text-espresso/60">
                          {formatInrFromPaise(unitPrice)} each
                        </p>
                      </div>
                      <span className="shrink-0 font-semibold text-espresso">
                        {formatInrFromPaise(item.line_total_paise)}
                      </span>
                    </div>

                    <div className="mt-1.5 flex items-center justify-between">
                      <div className="inline-flex items-center gap-1 rounded-lg border border-oat bg-porcelain px-1 py-0.5">
                        <button
                          type="button"
                          aria-label={`Decrease ${item.dish_name}`}
                          disabled={isItemBusy || Boolean(busyItemId)}
                          onClick={() =>
                            void handleQuantityChange(
                              item.id,
                              item.quantity - 1,
                              cart.cart_version
                            )
                          }
                          className="rounded p-1 text-espresso/75 hover:bg-oat/50 disabled:opacity-40"
                        >
                          <Minus className="size-3" />
                        </button>
                        <span className="min-w-[1.25rem] text-center text-xs font-semibold">
                          {item.quantity}
                        </span>
                        <button
                          type="button"
                          aria-label={`Increase ${item.dish_name}`}
                          disabled={isItemBusy || Boolean(busyItemId)}
                          onClick={() =>
                            void handleQuantityChange(
                              item.id,
                              item.quantity + 1,
                              cart.cart_version
                            )
                          }
                          className="rounded p-1 text-espresso/75 hover:bg-oat/50 disabled:opacity-40"
                        >
                          <Plus className="size-3" />
                        </button>
                      </div>

                      <button
                        type="button"
                        aria-label={`Remove ${item.dish_name}`}
                        disabled={isItemBusy || Boolean(busyItemId)}
                        onClick={() => void handleRemove(item.id)}
                        className="rounded p-1 text-espresso/45 hover:text-[#B83B32] disabled:opacity-40"
                      >
                        <Trash2 className="size-3.5" />
                      </button>
                    </div>
                  </li>
                );
              })}
            </ul>
          </div>

          <div className="space-y-3 border-t border-oat pt-3">
            {actionError && (
              <p className="text-xs font-medium text-[#B83B32]">
                {actionError}
              </p>
            )}
            <div className="flex items-center justify-between text-xs text-espresso/75">
              <span>Server Subtotal</span>
              <span className="font-semibold text-espresso">
                {formatInrFromPaise(cart.subtotal_paise)}
              </span>
            </div>
            {typeof cart.estimated_total_paise === "number" && (
              <div className="flex items-center justify-between text-sm font-bold text-espresso">
                <span>Estimated Total</span>
                <span>{formatInrFromPaise(cart.estimated_total_paise)}</span>
              </div>
            )}
            <div className="flex flex-col gap-2">
              {onRequestPreview && (
                <Button
                  type="button"
                  disabled={isChatBusy || Boolean(busyItemId)}
                  onClick={onRequestPreview}
                  className="w-full"
                >
                  Preview Order in Chat
                </Button>
              )}
              <Link
                to="/cart"
                className="text-center text-xs font-medium text-espresso/70 underline hover:text-espresso"
              >
                Open Full Cart
              </Link>
            </div>
          </div>
        </div>
      )}
    </aside>
  );
}
