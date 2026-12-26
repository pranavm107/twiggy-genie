import { useEffect, useRef, useState } from "react";
import {
  ArrowUpRight,
  Menu,
  Package,
  ShoppingBag,
  Sparkles,
  User as UserIcon,
  X,
} from "lucide-react";
import { Link, NavLink, useNavigate } from "react-router-dom";
import { Brand } from "@/components/layout/brand";
import { Button } from "@/components/ui/button";
import { logoutUser } from "@/services/auth-service";
import { useAuthStore } from "@/stores/auth-store";

export function Navbar() {
  const [mobileOpen, setMobileOpen] = useState(false);
  const toggleButtonRef = useRef<HTMLButtonElement>(null);
  const { user, accessToken } = useAuthStore();
  const navigate = useNavigate();
  const isAuthenticated = Boolean(accessToken && user);

  useEffect(() => {
    if (!mobileOpen) return;
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        setMobileOpen(false);
        toggleButtonRef.current?.focus();
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [mobileOpen]);

  async function handleLogout() {
    await logoutUser();
    setMobileOpen(false);
    navigate("/login");
  }

  const navClass = ({ isActive }: { isActive: boolean }) =>
    isActive
      ? "whitespace-nowrap text-coral"
      : "whitespace-nowrap hover:text-coral";

  return (
    <header className="sticky top-0 z-50 border-b border-oat/70 bg-porcelain/95 backdrop-blur-sm">
      <nav
        aria-label="Primary navigation"
        className="container flex h-20 items-center justify-between gap-4"
      >
        <Link to="/" aria-label="Twiggy Genie home" className="shrink-0">
          <Brand />
        </Link>

        <div className="hidden items-center gap-5 text-sm font-semibold lg:flex xl:gap-6">
          <NavLink to="/discover" className={navClass}>
            Discover
          </NavLink>
          <NavLink to="/genie" className={navClass}>
            <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
              <Sparkles className="size-3.5 text-coral" />
              Genie
            </span>
          </NavLink>
          {isAuthenticated && (
            <>
              <NavLink to="/cart" className={navClass}>
                <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
                  <ShoppingBag className="size-3.5" />
                  Cart
                </span>
              </NavLink>
              <NavLink to="/orders" className={navClass}>
                <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
                  <Package className="size-3.5" />
                  Orders
                </span>
              </NavLink>
            </>
          )}
        </div>

        <div className="hidden shrink-0 items-center gap-3 lg:flex">
          {isAuthenticated ? (
            <>
              <Link to="/profile">
                <Button variant="ghost" className="max-w-[12rem] whitespace-nowrap">
                  <UserIcon className="mr-2 size-4 shrink-0" />
                  <span className="truncate">{user?.display_name}</span>
                </Button>
              </Link>
              <Button variant="outline" className="whitespace-nowrap" onClick={handleLogout}>
                Log out
              </Button>
            </>
          ) : (
            <>
              <Link to="/login">
                <Button variant="ghost" className="whitespace-nowrap">
                  Log in
                </Button>
              </Link>
              <Link to="/register">
                <Button className="whitespace-nowrap">
                  Get started
                  <ArrowUpRight className="ml-2 size-4" />
                </Button>
              </Link>
            </>
          )}
        </div>

        <button
          ref={toggleButtonRef}
          className="rounded-lg p-2 lg:hidden"
          aria-label={mobileOpen ? "Close navigation" : "Open navigation"}
          aria-expanded={mobileOpen}
          aria-controls="mobile-navigation"
          type="button"
          onClick={() => setMobileOpen((prev) => !prev)}
        >
          {mobileOpen ? <X className="size-6" /> : <Menu className="size-6" />}
        </button>
      </nav>

      {mobileOpen && (
        <div
          id="mobile-navigation"
          className="border-t border-oat/70 bg-porcelain px-6 py-4 lg:hidden"
        >
          <div className="flex flex-col gap-3 text-sm font-semibold">
            <Link to="/discover" onClick={() => setMobileOpen(false)}>
              Discover
            </Link>
            <Link to="/genie" onClick={() => setMobileOpen(false)}>
              Genie AI
            </Link>
            {isAuthenticated ? (
              <>
                <Link to="/cart" onClick={() => setMobileOpen(false)}>
                  Cart
                </Link>
                <Link to="/orders" onClick={() => setMobileOpen(false)}>
                  Orders
                </Link>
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
                <Link to="/register" onClick={() => setMobileOpen(false)}>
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
