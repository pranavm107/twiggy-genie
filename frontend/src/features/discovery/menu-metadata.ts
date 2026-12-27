import type {
  AllergenInfo,
  AllergenVerificationStatus,
  DishSummary,
  MenuCategoryGroup,
} from "@/services/discovery-service";

export const CATEGORY_UNAVAILABLE_LABEL = "Category unavailable";

export interface NormalizedCategoryGroup {
  key: string;
  label: string;
  isFallback: boolean;
  dishes: DishSummary[];
}

export interface AllergenStatusPresentation {
  status: AllergenVerificationStatus;
  badgeLabel: string;
  message: string;
}

const ALLERGEN_STATUS_MAP: Record<
  AllergenVerificationStatus,
  AllergenStatusPresentation
> = {
  verified_complete: {
    status: "verified_complete",
    badgeLabel: "Verified",
    message: "Allergen information verified.",
  },
  partial: {
    status: "partial",
    badgeLabel: "Partial info",
    message: "Some allergen information is unavailable. Please exercise caution.",
  },
  unverified: {
    status: "unverified",
    badgeLabel: "Unverified",
    message: "Allergen information has not been verified.",
  },
};

/**
 * Normalize a backend menu category label without inventing categories from
 * dish names or substituting the restaurant's cuisine.
 */
export function normalizeCategoryLabel(rawCategory?: string | null): {
  label: string;
  isFallback: boolean;
} {
  const trimmed = (rawCategory ?? "").trim();
  if (!trimmed || trimmed.toLowerCase() === "unknown") {
    return { label: CATEGORY_UNAVAILABLE_LABEL, isFallback: true };
  }
  return { label: trimmed, isFallback: false };
}

/**
 * Group menu categories safely: drop empty sections, normalize missing/unknown
 * labels, and merge duplicate normalized category headings.
 */
export function normalizeMenuCategories(
  categories: MenuCategoryGroup[] | undefined | null
): NormalizedCategoryGroup[] {
  if (!categories?.length) {
    return [];
  }

  const grouped = new Map<string, NormalizedCategoryGroup>();

  for (const group of categories) {
    if (!group.dishes || group.dishes.length === 0) {
      continue;
    }

    const { label, isFallback } = normalizeCategoryLabel(group.category);
    const key = isFallback ? "__category_unavailable__" : label.toLowerCase();
    const existing = grouped.get(key);

    if (existing) {
      const seenIds = new Set(existing.dishes.map((d) => d.id));
      for (const dish of group.dishes) {
        if (!seenIds.has(dish.id)) {
          existing.dishes.push(dish);
          seenIds.add(dish.id);
        }
      }
    } else {
      grouped.set(key, {
        key,
        label,
        isFallback,
        dishes: [...group.dishes],
      });
    }
  }

  return Array.from(grouped.values());
}

/**
 * Resolve the authoritative allergen metadata status from `dish.allergen_safety.status`.
 * Missing, null, or unrecognized values always fail closed to `unverified`.
 */
export function resolveAllergenMetadataStatus(
  dish: Pick<DishSummary, "allergen_safety">
): AllergenVerificationStatus {
  const status = dish.allergen_safety?.status;
  if (
    status === "verified_complete" ||
    status === "partial" ||
    status === "unverified"
  ) {
    return status;
  }
  return "unverified";
}

export function getAllergenStatusPresentation(
  dish: Pick<DishSummary, "allergen_safety">
): AllergenStatusPresentation {
  const status = resolveAllergenMetadataStatus(dish);
  return ALLERGEN_STATUS_MAP[status];
}

/**
 * Return known present allergens for display separately from metadata completeness.
 * An empty list never implies a dish is allergen-free.
 */
export function getKnownPresentAllergens(
  allergens: AllergenInfo[] | undefined | null
): string[] {
  if (!allergens?.length) {
    return [];
  }
  return allergens
    .filter(
      (a) => a.status === "present_declared" || a.status === "present_verified"
    )
    .map((a) => (a.display_name || a.code).trim())
    .filter(Boolean);
}

