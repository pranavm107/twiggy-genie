import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, Plus, ShieldCheck } from "lucide-react";
import { Link, useParams } from "react-router-dom";
import { Footer } from "@/components/layout/footer";
import { Navbar } from "@/components/navigation/navbar";
import { Button } from "@/components/ui/button";
import { CardSkeleton, EmptyState } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/use-toast";
import { cartService } from "@/services/cart-service";
import { discoveryService } from "@/services/discovery-service";

export function RestaurantDetailPage() {
  const { restaurantId = "" } = useParams();
  const { showToast } = useToast();
  const [q, setQ] = useState("");
  const [vegType, setVegType] = useState("");
  const [jainOnly, setJainOnly] = useState(false);
  const [addingId, setAddingId] = useState<string | null>(null);

  const menuQuery = useQuery({
    queryKey: ["restaurant-menu", restaurantId, q, vegType, jainOnly],
    queryFn: () =>
      discoveryService.getRestaurantMenu(restaurantId, {
        q: q.trim() || undefined,
        veg_type: vegType || undefined,
        jain_friendly: jainOnly ? true : undefined,
        page_size: 50,
      }),
    enabled: Boolean(restaurantId),
  });

  async function handleAdd(dishId: string, dishName: string) {
    setAddingId(dishId);
    try {
      await cartService.addItem(dishId, 1);
      showToast(`Added ${dishName} to your cart.`, "success");
    } catch (err) {
      showToast(
        err instanceof Error ? err.message : "Could not add item to cart.",
        "error"
      );
    } finally {
      setAddingId(null);
    }
  }

  const restaurant = menuQuery.data?.restaurant;

  return (
    <div className="min-h-screen bg-porcelain text-espresso">
      <Navbar />
      <main className="container py-10">
        {menuQuery.isLoading ? (
          <CardSkeleton count={4} />
        ) : menuQuery.isError || !restaurant ? (
          <EmptyState
            title="Restaurant unavailable"
            description="Could not load this restaurant or its menu."
            action={
              <Link to="/discover">
                <Button variant="outline">Back to Discover</Button>
              </Link>
            }
          />
        ) : (
          <>
            <section className="rounded-[24px] border border-oat bg-[#FFFCF7] p-6">
              <div className="flex flex-wrap items-start justify-between gap-4">
                <div>
                  <h1 className="font-display text-4xl">{restaurant.name}</h1>
                  <p className="mt-1 text-sm text-espresso/70">
                    {restaurant.cuisine} · {restaurant.city} · Hours:{" "}
                    {restaurant.open_hours}
                  </p>
                  <p className="mt-3 max-w-2xl text-sm text-espresso/80">
                    {restaurant.description}
                  </p>
                </div>
                <div className="flex flex-col items-end gap-2">
                  <span className="rounded-full bg-oat/70 px-3 py-1 text-xs font-semibold">
                    ★ {restaurant.rating} · {restaurant.operating_status}
                  </span>
                  <Link to="/cart">
                    <Button variant="outline">Go to Cart</Button>
                  </Link>
                </div>
              </div>
            </section>

            <section className="mt-6 flex flex-wrap items-center gap-3 rounded-[20px] border border-oat bg-[#FFFCF7] p-4">
              <input
                type="text"
                value={q}
                onChange={(e) => setQ(e.target.value)}
                placeholder="Filter menu dishes..."
                className="flex-1 rounded-xl border border-oat bg-porcelain px-3 py-2 text-sm outline-none focus:border-coral"
              />
              <select
                aria-label="Dietary filter"
                value={vegType}
                onChange={(e) => setVegType(e.target.value)}
                className="rounded-xl border border-oat bg-porcelain px-3 py-2 text-sm outline-none focus:border-coral"
              >
                <option value="">All dietary types</option>
                <option value="veg">Vegetarian</option>
                <option value="egg">Egg</option>
                <option value="nonveg">Non-Vegetarian</option>
              </select>
              <label className="inline-flex cursor-pointer items-center gap-2 text-xs font-semibold">
                <input
                  type="checkbox"
                  checked={jainOnly}
                  onChange={(e) => setJainOnly(e.target.checked)}
                />
                Jain-friendly only
              </label>
            </section>

            <section className="mt-8 space-y-8">
              {!menuQuery.data?.categories.length ? (
                <EmptyState
                  title="No dishes match"
                  description="Try clearing your menu filters."
                />
              ) : (
                menuQuery.data.categories.map((group) => (
                  <div key={group.category}>
                    <h2 className="font-display text-2xl capitalize">
                      {group.category}
                    </h2>
                    <div className="mt-4 grid gap-4 md:grid-cols-2">
                      {group.dishes.map((dish) => {
                        const verified =
                          dish.allergen_metadata_status === "verified_complete";
                        const canAdd =
                          restaurant.operating_status === "open" &&
                          dish.availability_status === "available";
                        return (
                          <div
                            key={dish.id}
                            className="flex flex-col justify-between rounded-[20px] border border-oat bg-[#FFFCF7] p-5"
                          >
                            <div>
                              <div className="flex items-start justify-between gap-2">
                                <h3 className="text-base font-bold">
                                  {dish.name}
                                </h3>
                                <span className="text-sm font-bold text-espresso">
                                  ₹{(dish.price_paise / 100).toFixed(2)}
                                </span>
                              </div>
                              <p className="mt-1 text-xs text-espresso/65">
                                {dish.veg_type}
                                {dish.jain_friendly ? " · Jain-friendly" : ""} ·
                                Spice {dish.spice_level}/5 · Prep{" "}
                                {dish.prep_minutes}m · {dish.availability_status}
                              </p>
                              <div className="mt-3 flex items-start gap-2 rounded-xl bg-porcelain px-3 py-2 text-xs">
                                {verified ? (
                                  <ShieldCheck className="mt-0.5 size-4 shrink-0 text-[#2E7D5B]" />
                                ) : (
                                  <AlertTriangle className="mt-0.5 size-4 shrink-0 text-[#B7791F]" />
                                )}
                                <span>{dish.allergen_safety.safety_note}</span>
                              </div>
                            </div>

                            <div className="mt-4 flex justify-end">
                              <Button
                                disabled={!canAdd || addingId === dish.id}
                                onClick={() => void handleAdd(dish.id, dish.name)}
                              >
                                <Plus className="mr-1.5 size-4" />
                                {addingId === dish.id
                                  ? "Adding..."
                                  : canAdd
                                    ? "Add to Cart"
                                    : "Unavailable"}
                              </Button>
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                ))
              )}
            </section>
          </>
        )}
      </main>
      <Footer />
    </div>
  );
}
