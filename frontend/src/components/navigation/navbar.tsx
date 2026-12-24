import { Link } from "react-router-dom";
import { ArrowUpRight, Menu } from "lucide-react";
import { Brand } from "@/components/layout/brand";
import { Button } from "@/components/ui/button";

export function Navbar() {
  return (
    <header className="sticky top-0 z-50 border-b border-oat/70 bg-porcelain/95 backdrop-blur-sm">
      <nav className="container flex h-20 items-center justify-between">
        <Link to="/" aria-label="Twiggy Genie home">
          <Brand />
        </Link>

        <div className="hidden items-center gap-8 text-sm font-semibold md:flex">
          <Link to="/restaurants" className="hover:text-coral">
            Discover
          </Link>
          <a href="#how-it-works" className="hover:text-coral">
            How it works
          </a>
          <a href="#about" className="hover:text-coral">
            About
          </a>
        </div>

        <div className="hidden items-center gap-3 md:flex">
          <Link to="/login">
            <Button variant="ghost">Log in</Button>
          </Link>
          <Link to="/signup">
            <Button>
              Get started
              <ArrowUpRight className="ml-2 size-4" />
            </Button>
          </Link>
        </div>

        <button
          className="rounded-lg p-2 md:hidden"
          aria-label="Open navigation"
          type="button"
        >
          <Menu className="size-6" />
        </button>
      </nav>
    </header>
  );
}

