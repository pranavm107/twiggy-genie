import { apiRequest, cancelInFlightRefresh } from "@/services/api-client";
import { useAuthStore, type AuthUser } from "@/stores/auth-store";

export interface AuthResponse {
  access_token: string;
  token_type: "bearer";
  expires_in: number;
  user: AuthUser;
}

export interface UserProfile {
  user_id: string;
  city: string | null;
  delivery_address: string | null;
  diet_preference: "veg" | "egg" | "nonveg";
  jain_friendly: boolean;
  preferred_cuisines: string[];
  allergen_preferences: string[];
  budget_paise: number | null;
  profile_version: number;
  updated_at: string;
}

export interface UserProfileUpdateInput {
  city: string | null;
  delivery_address: string | null;
  diet_preference: "veg" | "egg" | "nonveg";
  jain_friendly: boolean;
  preferred_cuisines: string[];
  allergen_preferences: string[];
  budget_paise: number | null;
}

export async function registerUser(input: {
  email: string;
  password: string;
  display_name: string;
}): Promise<AuthResponse> {
  const data = await apiRequest<AuthResponse>(
    "/api/v1/auth/register",
    {
      method: "POST",
      body: JSON.stringify(input),
    },
    false
  );
  useAuthStore.getState().setSession(data.access_token, data.user);
  return data;
}

export async function loginUser(input: {
  email: string;
  password: string;
}): Promise<AuthResponse> {
  const data = await apiRequest<AuthResponse>(
    "/api/v1/auth/login",
    {
      method: "POST",
      body: JSON.stringify(input),
    },
    false
  );
  useAuthStore.getState().setSession(data.access_token, data.user);
  return data;
}

export async function logoutUser(): Promise<void> {
  // Invalidate local session and abort any in-flight refresh immediately so a
  // delayed refresh response cannot restore authentication after logout.
  cancelInFlightRefresh();
  useAuthStore.getState().clearSession();
  await apiRequest<{ message: string }>(
    "/api/v1/auth/logout",
    { method: "POST" },
    false
  );
}

export async function updateAccount(display_name: string): Promise<AuthUser> {
  const user = await apiRequest<AuthUser>("/api/v1/users/me", {
    method: "PATCH",
    body: JSON.stringify({ display_name }),
  });
  useAuthStore.getState().setUser(user);
  return user;
}

export async function getMyProfile(): Promise<UserProfile> {
  return apiRequest<UserProfile>("/api/v1/users/me/profile");
}

export async function updateMyProfile(
  input: UserProfileUpdateInput
): Promise<UserProfile> {
  return apiRequest<UserProfile>("/api/v1/users/me/profile", {
    method: "PUT",
    body: JSON.stringify(input),
  });
}

