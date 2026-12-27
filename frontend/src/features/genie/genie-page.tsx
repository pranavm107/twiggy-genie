import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  CheckCircle2,
  MessageSquarePlus,
  Send,
  ShieldCheck,
  Sparkles,
  Trash2,
} from "lucide-react";
import { Link } from "react-router-dom";
import { Navbar } from "@/components/navigation/navbar";
import { Button } from "@/components/ui/button";
import { LiveCartPanel } from "@/features/genie/live-cart-panel";
import { LiveOrderTracker } from "@/features/genie/live-order-tracker";
import { formatInrFromPaise } from "@/lib/utils";
import { cartService } from "@/services/cart-service";
import {
  genieService,
  type ConversationDetail,
  type ConversationSummary,
  type PreviewDataPayload,
  type TransactionApprovalResult,
} from "@/services/genie-service";

const CART_MUTATING_TOOLS = new Set([
  "add_to_cart",
  "update_cart_item",
  "remove_from_cart",
]);

function formatOrderStatusLabel(statusValue: string): string {
  if (statusValue === "confirmed") return "Confirmed";
  return statusValue
    .replace(/_/g, " ")
    .replace(/\b\w/g, (ch) => ch.toUpperCase());
}

function getPreviewBadgeLabel(statusValue: string): string {
  if (statusValue === "consumed") return "Order placed · Completed";
  if (statusValue === "expired") return "Expired";
  if (statusValue === "revoked") return "Revoked";
  return statusValue;
}

function OrderConfirmationCard({
  preview,
  currentCartVersion,
  onOrderConfirmed,
}: {
  preview: PreviewDataPayload;
  currentCartVersion?: number;
  onOrderConfirmed: () => Promise<void> | void;
}) {
  const queryClient = useQueryClient();
  const tx = preview.transaction_authorization;
  const [localResult, setLocalResult] =
    useState<TransactionApprovalResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const txQuery = useQuery({
    queryKey: ["transaction-authorization", tx.authorization_id],
    queryFn: () => genieService.getTransactionStatus(tx.authorization_id),
    enabled: Boolean(tx.authorization_id),
    retry: false,
  });

  const status =
    localResult?.authorization_status === "consumed"
      ? "consumed"
      : txQuery.data?.authorization_status ??
        localResult?.authorization_status ??
        tx.authorization_status;
  const completedOrder =
    localResult?.order ?? txQuery.data?.order ?? tx.order ?? null;
  const isCompleted = status === "consumed" && Boolean(completedOrder);
  const isTerminalNonConsumed = status === "expired" || status === "revoked";

  const txCartVersion = (
    tx as PreviewDataPayload["transaction_authorization"] & {
      cart_version?: number;
    }
  ).cart_version;
  const isStale =
    !isCompleted &&
    !isTerminalNonConsumed &&
    typeof currentCartVersion === "number" &&
    typeof txCartVersion === "number" &&
    currentCartVersion !== txCartVersion &&
    (status === "pending_primary" || status === "pending_secondary");

  async function reconcileTransactionAfterError(fallbackMessage: string) {
    try {
      const authoritative = await genieService.getTransactionStatus(
        tx.authorization_id
      );
      queryClient.setQueryData(
        ["transaction-authorization", tx.authorization_id],
        authoritative
      );
      setLocalResult(authoritative);
      if (authoritative.authorization_status === "consumed" && authoritative.order) {
        setErr(null);
        try {
          await onOrderConfirmed();
        } catch {
          // Cart/order cache refresh errors are surfaced independently.
        }
        return;
      }
      setErr(fallbackMessage);
    } catch {
      setErr(fallbackMessage);
    }
  }

  async function handleApprove(mode: "primary" | "secondary") {
    if (isStale || busy || isCompleted || isTerminalNonConsumed) return;
    setBusy(true);
    setErr(null);
    try {
      const res =
        mode === "secondary"
          ? await genieService.approveAndConfirmSecondary(tx.authorization_id)
          : await genieService.approveAndConfirmPrimary(tx.authorization_id);
      queryClient.setQueryData(
        ["transaction-authorization", tx.authorization_id],
        res
      );
      setLocalResult(res);
      if (res.order) {
        try {
          await onOrderConfirmed();
        } catch {
          // Completed order remains visible even if cart refresh fails.
        }
      }
    } catch (e) {
      const fallbackMessage =
        e instanceof Error
          ? e.message
          : mode === "secondary"
            ? "Secondary approval failed."
            : "Approval failed.";
      await reconcileTransactionAfterError(fallbackMessage);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mt-3 rounded-[20px] border border-oat bg-[#FFFCF7] p-4 shadow-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 text-xs font-semibold tracking-wide text-espresso">
          <ShieldCheck className="size-4 text-[#2E7D5B]" />
          {isCompleted ? "HISTORICAL ORDER PREVIEW" : "TRUSTLEDGER ORDER PREVIEW"}
        </div>
        <span
          className={`rounded-full px-2.5 py-0.5 text-xs font-medium ${
            isCompleted
              ? "bg-[#2E7D5B]/15 text-[#2E7D5B]"
              : isTerminalNonConsumed
                ? "bg-amber-100 text-amber-900"
                : "bg-oat/70 text-espresso"
          }`}
        >
          {getPreviewBadgeLabel(status)}
        </span>
      </div>

      {isCompleted && completedOrder ? (
        <div className="mt-3 space-y-3">
          <div className="rounded-2xl border border-[#2E7D5B]/25 bg-[#2E7D5B]/10 p-3.5 text-espresso">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2 text-sm font-bold text-[#2E7D5B]">
                <CheckCircle2 className="size-4 shrink-0" />
                <span>Order successfully placed</span>
              </div>
              <span className="rounded-full bg-[#2E7D5B] px-2.5 py-0.5 text-xs font-semibold text-white">
                {formatOrderStatusLabel(completedOrder.status)}
              </span>
            </div>

            <div className="mt-2.5 flex items-baseline justify-between gap-2 text-sm">
              <span className="font-semibold">
                {completedOrder.restaurant_name_snapshot ??
                  preview.order_preview.restaurant.name}
              </span>
              <span className="font-bold">
                {formatInrFromPaise(completedOrder.total_paise)}
              </span>
            </div>

            {completedOrder.items && completedOrder.items.length > 0 && (
              <ul className="mt-2 space-y-1 border-y border-[#2E7D5B]/15 py-2 text-xs">
                {completedOrder.items.map((item) => (
                  <li key={item.id} className="flex justify-between gap-2">
                    <span>
                      {item.dish_name_snapshot} × {item.quantity}
                    </span>
                    <span className="font-medium">
                      {formatInrFromPaise(item.line_total_paise)}
                    </span>
                  </li>
                ))}
              </ul>
            )}

            <div className="mt-2 space-y-1 text-xs text-espresso/80">
              <p>
                Order reference:{" "}
                <span className="font-mono font-semibold text-espresso">
                  {completedOrder.id}
                </span>
              </p>
              <p>
                Payment status: Not applicable to this simulated checkout.
              </p>
              <p className="font-medium text-espresso">
                Your order has been confirmed.
              </p>
              <p>Delivery progress is simulated.</p>
            </div>

            <div className="mt-3 flex flex-wrap gap-2">
              <Link
                to={`/orders/${completedOrder.id}`}
                className="inline-flex items-center justify-center rounded-xl border border-oat bg-[#FFFCF7] px-3 py-1.5 text-xs font-semibold text-espresso transition hover:border-coral"
              >
                View order
              </Link>
              <Link
                to={`/orders/${completedOrder.id}`}
                className="inline-flex items-center justify-center rounded-xl bg-coral px-3 py-1.5 text-xs font-semibold transition hover:bg-[#AD4029]"
              >
                <span className="text-white">Track order</span>
              </Link>
            </div>
          </div>

          <LiveOrderTracker
            key={completedOrder.id}
            orderId={completedOrder.id}
            initialStatus={completedOrder.status}
          />
        </div>
      ) : (
        <>
          <p className="mt-2 text-sm font-semibold text-espresso">
            {preview.order_preview.restaurant.name} ·{" "}
            {preview.transaction_authorization.delivery_city}
          </p>
          <p className="text-xs text-espresso/65">
            Deliver to: {preview.transaction_authorization.address_snapshot}
          </p>

          <ul className="mt-3 space-y-1 border-y border-oat/70 py-2 text-xs">
            {preview.order_preview.items.map((item) => (
              <li key={item.dish_id} className="flex justify-between">
                <span>
                  {item.dish_name} × {item.quantity}
                </span>
                <span className="font-medium">
                  {formatInrFromPaise(item.line_total_paise)}
                </span>
              </li>
            ))}
          </ul>

          <div className="mt-2 flex items-center justify-between text-sm font-bold text-espresso">
            <span>Server-Calculated Total</span>
            <span>{formatInrFromPaise(tx.amount_paise)}</span>
          </div>

          {err && (
            <p className="mt-2 text-xs font-medium text-[#B83B32]">{err}</p>
          )}

          {isStale && (
            <div className="mt-3 flex items-start gap-2 rounded-xl border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-900">
              <AlertTriangle className="mt-0.5 size-4 shrink-0" />
              <span>
                Stale preview: your cart changed (v{currentCartVersion}) after
                this preview (v{txCartVersion}). Ask Genie for a fresh order
                preview.
              </span>
            </div>
          )}

          {status === "expired" ? (
            <p className="mt-3 rounded-xl border border-oat bg-porcelain px-3 py-2 text-xs text-espresso/75">
              This order authorization has expired. Ask Genie for a fresh order
              preview to place an order.
            </p>
          ) : status === "revoked" ? (
            <p className="mt-3 rounded-xl border border-oat bg-porcelain px-3 py-2 text-xs text-espresso/75">
              This order authorization was revoked because the cart changed or
              it was superseded.
            </p>
          ) : status === "consumed" ? (
            <p className="mt-3 rounded-xl border border-oat bg-porcelain px-3 py-2 text-xs text-espresso/75">
              Order placed. This authorization has already been consumed.
            </p>
          ) : status === "pending_secondary" ? (
            <Button
              onClick={() => void handleApprove("secondary")}
              disabled={busy || isStale}
              className="mt-3 w-full"
            >
              {busy
                ? "Authorizing high-value order..."
                : "Approve Secondary Confirmation (> ₹2,000)"}
            </Button>
          ) : status === "pending_primary" ? (
            <Button
              onClick={() => void handleApprove("primary")}
              disabled={busy || isStale}
              className="mt-3 w-full"
            >
              {busy ? "Authorizing..." : "Confirm & Approve Order"}
            </Button>
          ) : null}
        </>
      )}
    </div>
  );
}

export function GeniePage() {
  const queryClient = useQueryClient();
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [active, setActive] = useState<ConversationDetail | null>(null);
  const [input, setInput] = useState("");
  const [streamingText, setStreamingText] = useState("");
  const [activeTool, setActiveTool] = useState<string | null>(null);
  const [isSending, setIsSending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const cartQuery = useQuery({
    queryKey: ["cart"],
    queryFn: () => cartService.getCart(),
  });

  useEffect(() => {
    let cancelled = false;
    genieService
      .listConversations()
      .then(async (res) => {
        if (cancelled) return;
        setConversations(res.items);
        if (res.items.length > 0) {
          const detail = await genieService.getConversation(res.items[0].id);
          if (!cancelled) setActive(detail);
        }
      })
      .catch(() => {
        if (!cancelled) setError("Could not load Genie conversations.");
      });
    return () => {
      cancelled = true;
    };
  }, []);

  async function handleNewChat() {
    setError(null);
    const created = await genieService.createConversation();
    setConversations((prev) => [created, ...prev]);
    const detail = await genieService.getConversation(created.id);
    setActive(detail);
  }

  async function handleSelect(id: string) {
    setError(null);
    const detail = await genieService.getConversation(id);
    setActive(detail);
  }

  async function handleDelete(id: string) {
    await genieService.deleteConversation(id);
    setConversations((prev) => prev.filter((c) => c.id !== id));
    if (active?.id === id) {
      setActive(null);
    }
  }

  async function sendMessageText(rawText: string) {
    const text = rawText.trim();
    if (!text || isSending) return;

    setError(null);
    setIsSending(true);
    setStreamingText("");
    setActiveTool(null);
    let cartMutated = false;

    try {
      let convId = active?.id;
      if (!convId) {
        const created = await genieService.createConversation();
        setConversations((prev) => [created, ...prev]);
        convId = created.id;
      }

      if (rawText === input) {
        setInput("");
      }
      await genieService.streamMessage(convId, text, (event, data) => {
        if (event === "tool_started") {
          setActiveTool(String(data.label ?? data.tool_name ?? "Working..."));
        } else if (event === "tool_completed") {
          setActiveTool(null);
          const toolName = String(data.tool_name ?? "");
          if (CART_MUTATING_TOOLS.has(toolName)) {
            cartMutated = true;
            void queryClient.invalidateQueries({ queryKey: ["cart"] });
          } else if (toolName === "place_order") {
            cartMutated = true;
            void queryClient.invalidateQueries({ queryKey: ["cart"] });
            void queryClient.invalidateQueries({ queryKey: ["orders"] });
            void queryClient.invalidateQueries({
              queryKey: ["transaction-authorization"],
            });
          }
        } else if (event === "tool_failed") {
          setActiveTool(null);
        } else if (event === "clarification_required") {
          const q = String(data.question ?? "");
          if (q) {
            setStreamingText(q);
          }
        } else if (event === "text_delta") {
          setStreamingText((prev) => prev + String(data.delta ?? ""));
        } else if (event === "error") {
          setError(String(data.message ?? "Genie stream error."));
        }
      });

      const updated = await genieService.getConversation(convId);
      setActive(updated);
      setStreamingText("");

      const latestMsg = updated.messages[updated.messages.length - 1];
      const hasCompletedCartTool = Boolean(
        latestMsg?.tool_events?.some(
          (te) =>
            te.status === "completed" &&
            (CART_MUTATING_TOOLS.has(te.tool_name) ||
              te.tool_name === "place_order")
        )
      );
      if (cartMutated || hasCompletedCartTool) {
        await Promise.all([
          queryClient.invalidateQueries({ queryKey: ["cart"] }),
          queryClient.invalidateQueries({ queryKey: ["orders"] }),
          queryClient.invalidateQueries({
            queryKey: ["transaction-authorization"],
          }),
        ]);
      }
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Failed to send message."
      );
    } finally {
      setIsSending(false);
      setActiveTool(null);
    }
  }

  async function handleSend(e: React.FormEvent) {
    e.preventDefault();
    await sendMessageText(input);
  }

  return (
    <main className="min-h-screen bg-porcelain text-espresso">
      <Navbar />
      <div className="container grid gap-6 py-8 lg:grid-cols-[260px_1fr_320px]">
        <aside className="rounded-[20px] border border-oat bg-[#FFFCF7] p-4">
          <Button onClick={handleNewChat} className="w-full">
            <MessageSquarePlus className="mr-2 size-4" />
            New Genie Chat
          </Button>
          <div className="mt-4 space-y-2">
            {conversations.map((c) => (
              <div
                key={c.id}
                className={`flex items-center justify-between rounded-xl px-3 py-2 text-sm ${
                  active?.id === c.id
                    ? "bg-oat/80 font-semibold"
                    : "hover:bg-oat/40"
                }`}
              >
                <button
                  type="button"
                  onClick={() => void handleSelect(c.id)}
                  className="truncate text-left flex-1"
                >
                  {c.title}
                </button>
                <button
                  type="button"
                  aria-label="Delete conversation"
                  onClick={() => void handleDelete(c.id)}
                  className="ml-2 text-espresso/45 hover:text-[#B83B32]"
                >
                  <Trash2 className="size-3.5" />
                </button>
              </div>
            ))}
          </div>
        </aside>

        <section className="flex min-h-[70vh] flex-col rounded-[20px] border border-oat bg-[#FFFCF7] p-5">
          <div className="flex items-center gap-2 border-b border-oat pb-3">
            <Sparkles className="size-5 text-coral" />
            <h1 className="font-display text-2xl">Genie Food Companion</h1>
          </div>

          <div className="flex-1 space-y-4 overflow-y-auto py-4">
            {!active?.messages.length && !streamingText && (
              <p className="text-sm text-espresso/60">
                Ask Genie to discover vegetarian or South Indian restaurants,
                inspect allergen-verified menus, manage your cart, or prepare a
                TrustLedger order preview.
              </p>
            )}

            {active?.messages.map((m) => (
              <div
                key={m.id}
                className={`max-w-2xl rounded-2xl px-4 py-3 text-sm ${
                  m.role === "user"
                    ? "ml-auto bg-espresso text-porcelain"
                    : "bg-porcelain text-espresso border border-oat"
                }`}
              >
                {m.tool_events && m.tool_events.length > 0 && (
                  <div className="mb-2 flex flex-wrap gap-1.5">
                    {m.tool_events.map((te, idx) => (
                      <span
                        key={`${m.id}-t-${idx}`}
                        className="rounded-full bg-oat/80 px-2.5 py-0.5 text-[11px] font-medium text-espresso/80"
                      >
                        {te.tool_name}: {te.status}
                      </span>
                    ))}
                  </div>
                )}
                <p className="whitespace-pre-wrap">{m.content}</p>
                {m.is_fallback && (
                  <span className="mt-2 inline-block text-[11px] text-espresso/55">
                    Deterministic fallback mode
                  </span>
                )}
                {m.preview_data && (
                  <OrderConfirmationCard
                    preview={m.preview_data}
                    currentCartVersion={cartQuery.data?.cart_version}
                    onOrderConfirmed={async () => {
                      await Promise.all([
                        queryClient.invalidateQueries({ queryKey: ["cart"] }),
                        queryClient.invalidateQueries({ queryKey: ["orders"] }),
                      ]);
                    }}
                  />
                )}
              </div>
            ))}

            {activeTool && (
              <div className="text-xs font-medium text-coral">{activeTool}...</div>
            )}
            {streamingText && (
              <div className="max-w-2xl rounded-2xl border border-oat bg-porcelain px-4 py-3 text-sm">
                <p className="whitespace-pre-wrap">{streamingText}</p>
              </div>
            )}
          </div>

          {error && (
            <p className="mb-2 text-xs font-medium text-[#B83B32]">{error}</p>
          )}

          <form onSubmit={handleSend} className="mt-2 flex gap-2 border-t border-oat pt-3">
            <input
              type="text"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="Ask Genie for restaurants, menus, cart updates, or checkout preview..."
              className="flex-1 rounded-xl border border-oat bg-porcelain px-4 py-2.5 text-sm outline-none focus:border-coral"
            />
            <Button type="submit" disabled={isSending || !input.trim()}>
              <Send className="mr-1.5 size-4" />
              Send
            </Button>
          </form>
        </section>

        <LiveCartPanel
          isChatBusy={isSending}
          onRequestPreview={() => void sendMessageText("preview my order")}
        />
      </div>
    </main>
  );
}
