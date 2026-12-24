import { useState } from "react";
import { ArrowUpRight, Menu, User as UserIcon, X } from "lucide-react";
import { Link, useNavigate } from "react-router-dom";
import { Brand } from "@/components/layout/brand";
import { Button } from "@/components/ui/button";
import { logoutUser } from "@/services/auth-service";
import { useAuthStore } from "@/stores/auth-store";

export function Navbar() {
  const [mobileOpen, setMobileOpen] = useState(false);
  const { user, accessToken } = useAuthStore();
  const navigate = useNavigate();
  const isAuthenticated = Boolean(accessToken && user);

  async function handleLogout() {
    await logoutUser();
    setMobileOpen(false);
    navigate("/login");
  }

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
          {isAuthenticated ? (
            <>
              <Link to="/profile">
                <Button variant="ghost">
                  <UserIcon className="mr-2 size-4" />
                  {user?.display_name}
                </Button>
              </Link>
              <Button variant="outline" onClick={handleLogout}>
                Log out
              </Button>
            </>
          ) : (
            <>
              <Link to="/login">
                <Button variant="ghost">Log in</Button>
              </Link>
              <Link to="/signup">
                <Button>
                  Get started
                  <ArrowUpRight className="ml-2 size-4" />
                </Button>
              </Link>
            </>
          )}
        </div>

        <button
          className="rounded-lg p-2 md:hidden"
          aria-label={mobileOpen ? "Close navigation" : "Open navigation"}
          aria-expanded={mobileOpen}
          type="button"
          onClick={() => setMobileOpen((prev) => !prev)}
        >
          {mobileOpen ? <X className="size-6" /> : <Menu className="size-6" />}
        </button>
      </nav>

      {mobileOpen && (
        <div className="border-t border-oat/70 bg-porcelain px-6 py-4 md:hidden">
          <div className="flex flex-col gap-3 text-sm font-semibold">
            <Link to="/restaurants" onClick={() => setMobileOpen(false)}>
              Discover
            </Link>
            {isAuthenticated ? (
              <>
                <Link to="/profile" onClick={() => setMobileOpen(false)}>
                  Profile ({user?.display_name})
                </Link>
                <Button variant="outline" onClick={handleLogout}>
                  Log out
                </Button>
              </>
            ) : (
              <>
                <Link to="/login" onClick={() => setMobileOpen(false)}>
                  <Button variant="ghost" className="w-full">
                    Log in
                  </Button>
                </Link>
                <Link to="/signup" onClick={() => setMobileOpen(false)}>
                  <Button className="w-full">Get started</Button>
                </Link>
              </>
            )}
          </div>
        </div>
      )}
    </header>
  );
}
