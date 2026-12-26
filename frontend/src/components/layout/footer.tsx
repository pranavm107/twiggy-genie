import { Link } from "react-router-dom";
import { Brand } from "@/components/layout/brand";

export function Footer() {
  return (
    <footer className="border-t border-oat bg-porcelain py-12 text-sm text-espresso/75">
      <div className="container grid gap-8 md:grid-cols-3">
        <div>
          <Brand />
          <p className="mt-3 max-w-xs text-xs leading-6 text-espresso/65">
            Modern culinary discovery and TrustLedger-protected ordering.
            Allergy and dietary checks are enforced server-side.
          </p>
        </div>
        <div>
          <h3 className="text-xs font-bold uppercase tracking-wider text-espresso">
            Explore
          </h3>
          <ul className="mt-3 space-y-2 text-xs">
            <li>
              <Link to="/discover" className="hover:text-coral">
                Restaurant Discovery
              </Link>
            </li>
            <li>
              <Link to="/genie" className="hover:text-coral">
                Genie AI Companion
              </Link>
            </li>
            <li>
              <Link to="/cart" className="hover:text-coral">
                Cart & TrustLedger Checkout
              </Link>
            </li>
            <li>
              <Link to="/orders" className="hover:text-coral">
                Orders & Tracking
              </Link>
            </li>
          </ul>
        </div>
        <div>
          <h3 className="text-xs font-bold uppercase tracking-wider text-espresso">
            Safety Principles
          </h3>
          <p className="mt-3 text-xs leading-6 text-espresso/65">
            Empty allergen metadata is never treated as allergen-free. Orders
            require explicit human confirmation before execution.
          </p>
        </div>
      </div>
    </footer>
  );
}

