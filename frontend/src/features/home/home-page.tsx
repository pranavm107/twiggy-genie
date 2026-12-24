import { ArrowRight, Sparkles, UtensilsCrossed } from "lucide-react";
import { motion } from "motion/react";
import { Link } from "react-router-dom";
import { Navbar } from "@/components/navigation/navbar";
import { Button } from "@/components/ui/button";

export function HomePage() {
  return (
    <main className="min-h-screen bg-porcelain">
      <Navbar />

      <section className="container grid min-h-[calc(100vh-80px)] items-center gap-12 py-16 lg:grid-cols-2">
        <motion.div
          initial={{ opacity: 0, y: 20 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.65, ease: "easeOut" }}
          className="max-w-xl"
        >
          <div className="mb-7 inline-flex items-center gap-2 rounded-full border border-oat px-4 py-2 text-xs font-semibold tracking-wide">
            <Sparkles className="size-4 text-coral" />
            A NEW WAY TO DISCOVER FOOD
          </div>

          <h1 className="font-display text-5xl leading-[1.08] tracking-tight sm:text-6xl lg:text-7xl">
            Good food.
            <span className="block text-coral">
              Better discoveries.
            </span>
          </h1>

          <p className="mt-7 max-w-lg text-base leading-8 text-espresso/70 sm:text-lg">
            Discover restaurants, explore dishes and find something
            worth craving with an intelligent food companion.
          </p>

          <div className="mt-9 flex flex-wrap gap-3">
            <Link to="/restaurants">
              <Button>
                Explore restaurants
                <ArrowRight className="ml-2 size-4" />
              </Button>
            </Link>
            <Link to="/genie">
              <Button variant="outline">
                Meet your Genie
              </Button>
            </Link>
          </div>

          <p className="mt-8 text-xs text-espresso/50">
            Intelligence that understands. Engineering that protects.
          </p>
        </motion.div>

        <motion.div
          initial={{ opacity: 0, scale: 0.96 }}
          animate={{ opacity: 1, scale: 1 }}
          transition={{ duration: 0.8, ease: "easeOut" }}
          className="relative"
        >
          <div className="relative aspect-[5/4] overflow-hidden rounded-[28px] bg-oat">
            {/* Temporary editorial placeholder until licensed hero-food.jpg is added */}
            <div
              className="flex h-full w-full flex-col items-center justify-center bg-gradient-to-br from-oat via-[#EFE8DD] to-saffron/30 p-8 text-center"
              role="img"
              aria-label="Placeholder for Twiggy Genie editorial food photography"
            >
              <div className="mb-3 flex size-14 items-center justify-center rounded-2xl bg-porcelain/80 text-coral shadow-sm">
                <UtensilsCrossed className="size-7" />
              </div>
              <p className="text-xs font-semibold uppercase tracking-widest text-espresso/60">
                Editorial Hero Photography Placeholder
              </p>
              <p className="mt-1 text-xs text-espresso/50">
                Add licensed photo at public/images/hero-food.jpg
              </p>
            </div>

            <div className="absolute bottom-5 left-5 right-5 rounded-2xl border border-white/40 bg-white/90 p-5 shadow-lg backdrop-blur-sm">
              <p className="text-xs font-semibold uppercase tracking-widest text-coral">
                Discover something special
              </p>
              <p className="mt-1 font-display text-2xl">
                Your next favourite meal awaits.
              </p>
            </div>
          </div>
        </motion.div>
      </section>
    </main>
  );
}

