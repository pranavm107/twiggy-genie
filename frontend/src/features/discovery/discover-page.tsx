import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Search, SlidersHorizontal } from "lucide-react";
import { Link, useSearchParams } from "react-router-dom";
import { Footer } from "@/components/layout/footer";
import { Navbar } from "@/components/navigation/navbar";
import { Button } from "@/components/ui/button";
import { CardSkeleton, EmptyState } from "@/components/ui/skeleton";
import { discoveryService } from "@/services/discovery-service";
import { useAuthStore } from "@/stores/auth-store";

export function DiscoverPage() {
  const [searchParams] = useSearchParams();
  const { accessToken } = useAuthStore();
  const [q, setQ] = useState(searchParams.get("q") ?? "");
  const [city, setCity] = useState("");
  const [cuisine, setCuisine] = useState(searchParams.get("cuisine") ?? "");
  const [operatingStatus, setOperatingStatus] = useState("");
  const [maxPriceInr, setMaxPriceInr] = useState("");
  const [sortBy, setSortBy] = useState<"relevance" | "rating" | "price_band" | "name">("rating");
  const [useProfile, setUseProfile] = useState(Boolean(accessToken));
  const [page, setPage] = useState(1);

  const maxPricePaise = maxPriceInr ? Number(maxPriceInr) * 100 : undefined;

  const query = useQuery({
    queryKey: [
      "restaurants",
      q,
      city,
      cuisine,
      operatingStatus,
      maxPricePaise,
      sortBy,
      useProfile,
      page,
    ],
    queryFn: () => {
      const params = {
        q: q.trim() || undefined,
        city: city.trim() || undefined,
        cuisine: cuisine.trim() || undefined,
        operating_status: operatingStatus || undefined,
        max_price_paise: maxPricePaise && maxPricePaise > 0 ? maxPricePaise : undefined,
        sort_by: sortBy,
        page,
        page_size: 12,
      };
      return useProfile && accessToken
        ? discoveryService.listPersonalizedRestaurants(params)
        : discoveryService.listRestaurants(params);
    },
  });

  const pagination = query.data?.pagination;

  return (
    <div className="min-h-screen bg-porcelain text-espresso">
      <Navbar />
      <main className="container py-10">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <h1 className="font-display text-4xl sm:text-5xl">
              Discover Restaurants
            </h1>
            <p className="mt-2 text-sm text-espresso/70">
              Backend-verified catalogue with deterministic dietary and allergen filtering.
            </p>
          </div>
          {accessToken && (
            <label className="inline-flex cursor-pointer items-center gap-2 rounded-full border border-oat bg-[#FFFCF7] px-4 py-2 text-xs font-semibold">
              <input
                type="checkbox"
                checked={useProfile}
                onChange={(e) => {
                  setUseProfile(e.target.checked);
                  setPage(1);
                }}
              />
              Apply my dietary & allergen profile
            </label>
          )}
        </div>

        <section className="mt-6 grid gap-3 rounded-[20px] border border-oat bg-[#FFFCF7] p-4 sm:grid-cols-2 lg:grid-cols-6">
          <div className="relative lg:col-span-2">
            <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-espresso/45" />
            <input
              type="text"
              value={q}
              onChange={(e) => {
                setQ(e.target.value);
                setPage(1);
              }}
              placeholder="Search restaurant name..."
              className="w-full rounded-xl border border-oat bg-porcelain py-2 pl-9 pr-3 text-sm outline-none focus:border-coral"
            />
          </div>
          <input
            type="text"
            value={city}
            onChange={(e) => {
              setCity(e.target.value);
              setPage(1);
            }}
            placeholder="City (e.g. Bengaluru)"
            className="rounded-xl border border-oat bg-porcelain px-3 py-2 text-sm outline-none focus:border-coral"
          />
          <input
            type="text"
            value={cuisine}
            onChange={(e) => {
              setCuisine(e.target.value);
              setPage(1);
            }}
            placeholder="Cuisine"
            className="rounded-xl border border-oat bg-porcelain px-3 py-2 text-sm outline-none focus:border-coral"
          />
          <select
            aria-label="Operating status"
            value={operatingStatus}
            onChange={(e) => {
              setOperatingStatus(e.target.value);
              setPage(1);
            }}
            className="rounded-xl border border-oat bg-porcelain px-3 py-2 text-sm outline-none focus:border-coral"
          >
            <option value="">All statuses</option>
            <option value="open">Open</option>
            <option value="closed">Closed</option>
            <option value="unknown">Unknown</option>
          </select>
          <div className="flex gap-2">
            <input
              type="number"
              min={1}
              value={maxPriceInr}
              onChange={(e) => {
                setMaxPriceInr(e.target.value);
                setPage(1);
              }}
              placeholder="Max ₹"
              className="w-24 rounded-xl border border-oat bg-porcelain px-3 py-2 text-sm outline-none focus:border-coral"
            />
            <select
              aria-label="Sort by"
              value={sortBy}
              onChange={(e) => {
                setSortBy(e.target.value as typeof sortBy);
                setPage(1);
              }}
              className="flex-1 rounded-xl border border-oat bg-porcelain px-2 py-2 text-sm outline-none focus:border-coral"
            >
              <option value="rating">Top rated</option>
              <option value="relevance">Relevance</option>
              <option value="price_band">Price band</option>
              <option value="name">Name</option>
            </select>
          </div>
        </section>

        <section className="mt-8">
          {query.isLoading ? (
            <CardSkeleton count={6} />
          ) : query.isError ? (
            <EmptyState
              title="Could not load restaurants"
              description={
                query.error instanceof Error
                  ? query.error.message
                  : "Please try again."
              }
            />
          ) : !query.data?.items.length ? (
            <EmptyState
              title="No matching restaurants"
              description="Try clearing or broadening your city, cuisine, or budget filters."
              action={
                <Button
                  variant="outline"
                  onClick={() => {
                    setQ("");
                    setCity("");
                    setCuisine("");
                    setOperatingStatus("");
                    setMaxPriceInr("");
                    setPage(1);
                  }}
                >
                  <SlidersHorizontal className="mr-2 size-4" />
                  Reset filters
                </Button>
              }
            />
          ) : (
            <>
              <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-3">
                {query.data.items.map((r) => (
                  <Link
                    key={r.id}
                    to={`/restaurants/${r.id}`}
                    className="group rounded-[20px] border border-oat bg-[#FFFCF7] p-5 transition hover:border-coral"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <h2 className="font-display text-2xl group-hover:text-coral">
                        {r.name}
                      </h2>
                      <span className="rounded-full bg-oat/70 px-2.5 py-0.5 text-xs font-semibold">
                        ★ {r.rating}
                      </span>
                    </div>
                    <p className="mt-1 text-xs font-medium text-espresso/65">
                      {r.cuisine} · {r.city} ·{" "}
                      <span
                        className={
                          r.operating_status === "open"
                            ? "text-[#2E7D5B]"
                            : "text-[#B83B32]"
                        }
                      >
                        {r.operating_status}
                      </span>
                    </p>
                    <p className="mt-3 line-clamp-2 text-sm text-espresso/75">
                      {r.description}
                    </p>
                    <p className="mt-3 text-xs text-espresso/55">
                      Hours: {r.open_hours} · Price band {r.price_band}/4
                    </p>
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

