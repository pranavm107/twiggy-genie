import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ShieldCheck } from "lucide-react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { Navbar } from "@/components/navigation/navbar";
import { Button } from "@/components/ui/button";
import {
  getMyProfile,
  logoutUser,
  updateAccount,
  updateMyProfile,
  type UserProfile,
} from "@/services/auth-service";
import { useAuthStore, type AuthUser } from "@/stores/auth-store";

const ALLERGEN_OPTIONS = [
  "peanut",
  "tree_nut",
  "dairy",
  "gluten",
  "soy",
  "egg",
  "shellfish",
];

const CUISINE_OPTIONS = [
  "South Indian",
  "North Indian",
  "Biryani",
  "Chinese",
  "Street Food",
  "Healthy",
  "Desserts",
  "Seafood",
];

function ProfileForm({
  user,
  initialProfile,
}: {
  user: AuthUser | null;
  initialProfile: UserProfile;
}) {
  const queryClient = useQueryClient();
  const [searchParams] = useSearchParams();
  const isOnboarding = searchParams.get("onboarding") === "1";
  const [displayName, setDisplayName] = useState(user?.display_name ?? "");
  const [city, setCity] = useState(initialProfile.city ?? "");
  const [deliveryAddress, setDeliveryAddress] = useState(
    initialProfile.delivery_address ?? ""
  );
  const [dietPreference, setDietPreference] = useState<"veg" | "egg" | "nonveg">(
    initialProfile.diet_preference
  );
  const [jainFriendly, setJainFriendly] = useState(initialProfile.jain_friendly);
  const [preferredCuisines, setPreferredCuisines] = useState<string[]>(
    initialProfile.preferred_cuisines
  );
  const [allergenPreferences, setAllergenPreferences] = useState<string[]>(
    initialProfile.allergen_preferences
  );
  const [budgetInr, setBudgetInr] = useState(
    initialProfile.budget_paise
      ? String(Math.round(initialProfile.budget_paise / 100))
      : ""
  );
  const [saveMessage, setSaveMessage] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const saveMutation = useMutation({
    mutationFn: async () => {
      const parsedBudget = budgetInr.trim() ? Number(budgetInr.trim()) : null;
      if (parsedBudget !== null && (!Number.isFinite(parsedBudget) || parsedBudget <= 0)) {
        throw new Error("Budget must be a positive amount in INR.");
      }
      if (displayName.trim() && displayName.trim() !== user?.display_name) {
        await updateAccount(displayName.trim());
      }
      return updateMyProfile({
        city: city.trim() || null,
        delivery_address: deliveryAddress.trim() || null,
        diet_preference: dietPreference,
        jain_friendly: jainFriendly,
        preferred_cuisines: preferredCuisines,
        allergen_preferences: allergenPreferences,
        budget_paise: parsedBudget ? Math.round(parsedBudget * 100) : null,
      });
    },
    onSuccess: (updated) => {
      queryClient.setQueryData(["my-profile"], updated);
      setErrorMessage(null);
      setSaveMessage(`Profile saved (version ${updated.profile_version}).`);
    },
    onError: (err: Error) => {
      setSaveMessage(null);
      setErrorMessage(err.message || "Failed to save profile.");
    },
  });

  function toggleList(list: string[], value: string, setter: (next: string[]) => void) {
    setter(
      list.includes(value) ? list.filter((item) => item !== value) : [...list, value]
    );
  }

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        saveMutation.mutate();
      }}
      className="mt-8 space-y-6 rounded-[24px] border border-oat bg-[#FFFCF7] p-8 shadow-sm"
    >
      {isOnboarding && (
        <div className="rounded-2xl border border-saffron/60 bg-saffron/15 p-4 text-xs text-espresso">
          <strong>Welcome to Twiggy Genie!</strong> Set your city, delivery
          address, dietary preference, and declared allergens so discovery and
          TrustLedger safety checks protect every order.
          <div className="mt-2 flex gap-3 font-semibold">
            <Link to="/discover" className="text-coral underline">
              Skip to Discover
            </Link>
            <Link to="/genie" className="text-coral underline">
              Open Genie AI
            </Link>
          </div>
        </div>
      )}
      {saveMessage && (
        <div className="rounded-xl border border-[#2E7D5B]/30 bg-[#2E7D5B]/10 px-4 py-3 text-sm text-[#2E7D5B]">
          {saveMessage}
        </div>
      )}
      {errorMessage && (
        <div className="rounded-xl border border-[#B83B32]/30 bg-[#B83B32]/10 px-4 py-3 text-sm text-[#B83B32]">
          {errorMessage}
        </div>
      )}

      <div className="grid gap-4 sm:grid-cols-2">
        <div>
          <label htmlFor="displayName" className="mb-1.5 block text-sm font-semibold">
            Display name
          </label>
          <input
            id="displayName"
            value={displayName}
            onChange={(e) => setDisplayName(e.target.value)}
            className="h-12 w-full rounded-xl border border-oat bg-porcelain/50 px-4 text-sm"
          />
        </div>
        <div>
          <label htmlFor="city" className="mb-1.5 block text-sm font-semibold">
            City
          </label>
          <input
            id="city"
            value={city}
            onChange={(e) => setCity(e.target.value)}
            placeholder="Bengaluru"
            className="h-12 w-full rounded-xl border border-oat bg-porcelain/50 px-4 text-sm"
          />
        </div>
      </div>

      <div>
        <label htmlFor="deliveryAddress" className="mb-1.5 block text-sm font-semibold">
          Delivery address
        </label>
        <textarea
          id="deliveryAddress"
          rows={2}
          value={deliveryAddress}
          onChange={(e) => setDeliveryAddress(e.target.value)}
          placeholder="Indiranagar, 100 Feet Road, Bengaluru"
          className="w-full rounded-xl border border-oat bg-porcelain/50 p-4 text-sm"
        />
      </div>

      <div className="grid gap-4 sm:grid-cols-2">
        <div>
          <label htmlFor="dietPreference" className="mb-1.5 block text-sm font-semibold">
            Dietary preference
          </label>
          <select
            id="dietPreference"
            value={dietPreference}
            onChange={(e) =>
              setDietPreference(e.target.value as "veg" | "egg" | "nonveg")
            }
            className="h-12 w-full rounded-xl border border-oat bg-porcelain/50 px-4 text-sm"
          >
            <option value="veg">Vegetarian</option>
            <option value="egg">Eggetarian</option>
            <option value="nonveg">Non-vegetarian</option>
          </select>
        </div>

        <div>
          <label htmlFor="budgetInr" className="mb-1.5 block text-sm font-semibold">
            Default budget (INR)
          </label>
          <input
            id="budgetInr"
            type="number"
            min={1}
            value={budgetInr}
            onChange={(e) => setBudgetInr(e.target.value)}
            placeholder="500"
            className="h-12 w-full rounded-xl border border-oat bg-porcelain/50 px-4 text-sm"
          />
        </div>
      </div>

      <label className="flex items-center gap-3 text-sm font-medium">
        <input
          type="checkbox"
          checked={jainFriendly}
          onChange={(e) => setJainFriendly(e.target.checked)}
          className="size-4 accent-coral"
        />
        Require Jain-friendly options
      </label>

      <div>
        <p className="mb-2 text-sm font-semibold">Preferred cuisines</p>
        <div className="flex flex-wrap gap-2">
          {CUISINE_OPTIONS.map((cuisine) => {
            const active = preferredCuisines.includes(cuisine);
            return (
              <button
                key={cuisine}
                type="button"
                onClick={() =>
                  toggleList(preferredCuisines, cuisine, setPreferredCuisines)
                }
                className={`rounded-full border px-3.5 py-1.5 text-xs font-semibold transition-colors ${
                  active
                    ? "border-espresso bg-espresso text-white"
                    : "border-oat bg-porcelain text-espresso hover:bg-oat/40"
                }`}
              >
                {cuisine}
              </button>
            );
          })}
        </div>
      </div>

      <div>
        <p className="mb-2 text-sm font-semibold">Allergens to avoid</p>
        <div className="flex flex-wrap gap-2">
          {ALLERGEN_OPTIONS.map((allergen) => {
            const active = allergenPreferences.includes(allergen);
            return (
              <button
                key={allergen}
                type="button"
                onClick={() =>
                  toggleList(allergenPreferences, allergen, setAllergenPreferences)
                }
                className={`rounded-full border px-3.5 py-1.5 text-xs font-semibold transition-colors ${
                  active
                    ? "border-coral bg-coral text-white"
                    : "border-oat bg-porcelain text-espresso hover:bg-oat/40"
                }`}
              >
                {allergen.replace("_", " ")}
              </button>
            );
          })}
        </div>
        <p className="mt-2 flex items-center gap-1.5 text-xs text-espresso/65">
          <ShieldCheck className="size-4 text-sage" />
          Items with unverified allergen metadata are never assumed safe for your declared allergens.
        </p>
      </div>

      <div className="pt-2">
        <Button type="submit" disabled={saveMutation.isPending}>
          {saveMutation.isPending ? "Saving…" : "Save preferences"}
        </Button>
      </div>
    </form>
  );
}

export function ProfilePage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { user } = useAuthStore();

  const profileQuery = useQuery({
    queryKey: ["my-profile"],
    queryFn: getMyProfile,
  });

  async function handleLogout() {
    await logoutUser();
    queryClient.clear();
    navigate("/login", { replace: true });
  }

  return (
    <main className="min-h-screen bg-porcelain">
      <Navbar />
      <section className="container py-12">
        <div className="mx-auto max-w-3xl">
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div>
              <p className="text-xs font-semibold uppercase tracking-widest text-coral">
                Account & Dietary Profile
              </p>
              <h1 className="mt-1 font-display text-4xl text-espresso">
                {user?.display_name ?? "Your Profile"}
              </h1>
              <p className="text-sm text-espresso/60">{user?.email}</p>
            </div>
            <Button variant="outline" onClick={handleLogout}>
              Log out
            </Button>
          </div>

          {profileQuery.isLoading ? (
            <p className="mt-8 text-sm text-espresso/70">Loading your profile…</p>
          ) : profileQuery.isError || !profileQuery.data ? (
            <div className="mt-8 rounded-xl border border-[#B83B32]/30 bg-[#B83B32]/10 p-4 text-sm text-[#B83B32]">
              Could not load your profile.
            </div>
          ) : (
            <ProfileForm
              key={profileQuery.data.profile_version}
              user={user}
              initialProfile={profileQuery.data}
            />
          )}
        </div>
      </section>
    </main>
  );
}
