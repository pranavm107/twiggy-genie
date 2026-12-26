import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  ArrowRight,
  CheckCircle2,
  Search,
  ShieldCheck,
  Sparkles,
  UtensilsCrossed,
} from "lucide-react";
import { motion } from "motion/react";
import { Link, useNavigate } from "react-router-dom";
import { Footer } from "@/components/layout/footer";
import { Navbar } from "@/components/navigation/navbar";
import { Button } from "@/components/ui/button";
import { CardSkeleton } from "@/components/ui/skeleton";
import { discoveryService } from "@/services/discovery-service";

const CUISINES = [
  "South Indian",
  "North Indian",
  "Biryani",
  "Street Food",
  "Coastal",
  "Desserts",
];

export function HomePage() {
  const [searchQuery, setSearchQuery] = useState("");
  const navigate = useNavigate();

  const featuredQuery = useQuery({
    queryKey: ["featured-restaurants"],
    queryFn: () => discoveryService.listRestaurants({ page_size: 6, sort_by: "rating" }),
  });

  function handleSearch(e: React.FormEvent) {
    e.preventDefault();
    const q = searchQuery.trim();
    navigate(q ? `/discover?q=${encodeURIComponent(q)}` : "/discover");
  }

  return (
    <div className="min-h-screen bg-porcelain text-espresso">
      <Navbar />

      <main>
        {/* Editorial Hero + Discovery Search */}
        <section className="container grid items-center gap-12 py-14 lg:grid-cols-2 lg:py-20">
          <motion.div
            initial={{ opacity: 0, y: 18 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.55, ease: "easeOut" }}
            className="max-w-xl"
          >
            <div className="mb-6 inline-flex items-center gap-2 rounded-full border border-oat bg-[#FFFCF7] px-4 py-2 text-xs font-semibold tracking-wide">
              <Sparkles className="size-4 text-coral" />
              MODERN CULINARY EDITORIAL
            </div>

            <h1 className="font-display text-5xl leading-[1.06] tracking-tight sm:text-6xl lg:text-7xl">
              Discover food that
              <span className="block text-coral">understands you.</span>
            </h1>

            <p className="mt-6 max-w-lg text-base leading-8 text-espresso/75 sm:text-lg">
              An intelligent food companion that understands your preferences,
              helps you discover the right meals and keeps every transaction
              under your control.
            </p>

            <form onSubmit={handleSearch} className="mt-8 flex flex-col gap-3 sm:flex-row">
              <div className="relative flex-1">
                <Search className="pointer-events-none absolute left-4 top-1/2 size-4 -translate-y-1/2 text-espresso/45" />
                <input
                  type="text"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Search restaurants, cities, or cuisines..."
                  className="w-full rounded-full border border-oat bg-[#FFFCF7] py-3 pl-11 pr-4 text-sm outline-none focus:border-coral"
                />
              </div>
              <Button type="submit">
                Search
                <ArrowRight className="ml-2 size-4" />
              </Button>
            </form>

            <div className="mt-6 flex flex-wrap gap-3">
              <Link to="/discover">
                <Button variant="outline">Explore restaurants</Button>
              </Link>
              <Link to="/genie">
                <Button variant="ghost">
                  <Sparkles className="mr-2 size-4 text-coral" />
                  Meet your Genie
                </Button>
              </Link>
            </div>
          </motion.div>

          <motion.div
            initial={{ opacity: 0, scale: 0.97 }}
            animate={{ opacity: 1, scale: 1 }}
            transition={{ duration: 0.65, ease: "easeOut" }}
            className="rounded-[28px] border border-oat bg-[#FFFCF7] p-8 shadow-sm"
          >
            <div className="flex items-center justify-between border-b border-oat pb-4">
              <span className="font-display text-2xl">TrustLedger & Genie</span>
              <ShieldCheck className="size-6 text-[#2E7D5B]" />
            </div>
            <ul className="mt-6 space-y-4 text-sm">
              <li className="flex items-start gap-3">
                <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-[#2E7D5B]" />
                <span>
                  <strong>Fail-closed allergen checks:</strong> unverified or
                  partial dish metadata is never presented as allergen-free.
                </span>
              </li>
              <li className="flex items-start gap-3">
                <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-[#2E7D5B]" />
                <span>
                  <strong>Server-authoritative pricing:</strong> every item and
                  total is computed in integer paise on the backend.
                </span>
              </li>
              <li className="flex items-start gap-3">
                <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-[#2E7D5B]" />
                <span>
                  <strong>Explicit human approval:</strong> Genie prepares
                  previews; only you authorize order execution.
                </span>
              </li>
            </ul>
          </motion.div>
        </section>

        {/* Cuisine Exploration */}
        <section className="border-y border-oat/70 bg-[#FFFCF7] py-12">
          <div className="container">
            <h2 className="font-display text-3xl">Explore by cuisine</h2>
            <div className="mt-5 flex flex-wrap gap-3">
              {CUISINES.map((c) => (
                <Link
                  key={c}
                  to={`/discover?cuisine=${encodeURIComponent(c)}`}
                  className="rounded-full border border-oat bg-porcelain px-5 py-2 text-sm font-medium transition hover:border-coral hover:text-coral"
                >
                  {c}
                </Link>
              ))}
            </div>
          </div>
        </section>

        {/* Featured Restaurants from Backend Catalogue */}
        <section className="container py-16">
          <div className="flex flex-wrap items-end justify-between gap-4">
            <div>
              <h2 className="font-display text-4xl">Featured from the catalogue</h2>
              <p className="mt-2 text-sm text-espresso/65">
                Live restaurant records from PostgreSQL.
              </p>
            </div>
            <Link to="/discover">
              <Button variant="outline">View all restaurants</Button>
            </Link>
          </div>

          <div className="mt-8">
            {featuredQuery.isLoading ? (
              <CardSkeleton count={3} />
            ) : featuredQuery.isError ? (
              <p className="text-sm text-espresso/65">
                Sign in or visit Discover to browse the full catalogue.
              </p>
            ) : (
              <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-3">
                {(featuredQuery.data?.items ?? []).map((r) => (
                  <Link
                    key={r.id}
                    to={`/restaurants/${r.id}`}
                    className="group rounded-[20px] border border-oat bg-[#FFFCF7] p-5 transition hover:border-coral"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <h3 className="font-display text-2xl group-hover:text-coral">
                        {r.name}
                      </h3>
                      <span className="rounded-full bg-oat/70 px-2.5 py-0.5 text-xs font-semibold">
                        ★ {r.rating}
                      </span>
                    </div>
                    <p className="mt-1 text-xs font-medium text-espresso/65">
                      {r.cuisine} · {r.city} · {r.operating_status}
                    </p>
                    <p className="mt-3 line-clamp-2 text-sm text-espresso/75">
                      {r.description}
                    </p>
                  </Link>
                ))}
              </div>
            )}
          </div>
        </section>

        {/* How Twiggy Genie Works & TrustLedger Explanation */}
        <section id="how-it-works" className="border-t border-oat/70 bg-[#FFFCF7] py-16">
          <div className="container grid gap-8 md:grid-cols-3">
            <div className="rounded-[20px] border border-oat bg-porcelain p-6">
              <UtensilsCrossed className="size-6 text-coral" />
              <h3 className="mt-4 font-display text-2xl">1. Set preferences</h3>
              <p className="mt-2 text-sm text-espresso/70">
                Save your city, vegetarian/egg/non-veg preference, Jain-friendly
                requirement, declared allergens, and budget.
              </p>
            </div>
            <div className="rounded-[20px] border border-oat bg-porcelain p-6">
              <Sparkles className="size-6 text-coral" />
              <h3 className="mt-4 font-display text-2xl">2. Converse with Genie</h3>
              <p className="mt-2 text-sm text-espresso/70">
                Ask in plain language. Genie searches verified backend data,
                explains uncertainty honestly, and prepares your cart.
              </p>
            </div>
            <div className="rounded-[20px] border border-oat bg-porcelain p-6">
              <ShieldCheck className="size-6 text-[#2E7D5B]" />
              <h3 className="mt-4 font-display text-2xl">3. Authorize with TrustLedger</h3>
              <p className="mt-2 text-sm text-espresso/70">
                Review the server-calculated preview and explicitly approve your
                order. Orders above ₹2,000 require secondary confirmation.
              </p>
            </div>
          </div>
        </section>

        {/* Final CTA */}
        <section id="about" className="container py-16 text-center">
          <h2 className="font-display text-4xl sm:text-5xl">
            Ready to explore safely?
          </h2>
          <p className="mx-auto mt-3 max-w-md text-sm text-espresso/70">
            Create an account to personalize discovery, chat with Genie, and
            place TrustLedger-protected orders.
          </p>
          <div className="mt-7 flex justify-center gap-3">
            <Link to="/register">
              <Button>Create account</Button>
            </Link>
            <Link to="/discover">
              <Button variant="outline">Browse restaurants</Button>
            </Link>
          </div>
        </section>
      </main>

      <Footer />
    </div>
  );
}
