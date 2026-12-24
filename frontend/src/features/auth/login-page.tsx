import { useState } from "react";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { z } from "zod";
import { Navbar } from "@/components/navigation/navbar";
import { Button } from "@/components/ui/button";
import { ApiError } from "@/services/api-client";
import { loginUser } from "@/services/auth-service";

const loginSchema = z.object({
  email: z.string().trim().email("Enter a valid email address."),
  password: z.string().min(1, "Enter your password."),
});

type LoginFormValues = z.infer<typeof loginSchema>;

export function LoginPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const [serverError, setServerError] = useState<string | null>(null);
  const redirectTo =
    (location.state as { from?: string } | null)?.from ?? "/profile";

  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<LoginFormValues>({
    resolver: zodResolver(loginSchema),
  });

  async function onSubmit(values: LoginFormValues) {
    setServerError(null);
    try {
      await loginUser(values);
      navigate(redirectTo, { replace: true });
    } catch (err) {
      setServerError(
        err instanceof ApiError
          ? err.message
          : "Unable to sign in right now. Please try again."
      );
    }
  }

  return (
    <main className="min-h-screen bg-porcelain">
      <Navbar />
      <section className="container flex min-h-[calc(100vh-80px)] items-center justify-center py-12">
        <div className="w-full max-w-md rounded-[24px] border border-oat bg-[#FFFCF7] p-8 shadow-sm">
          <p className="text-xs font-semibold uppercase tracking-widest text-coral">
            Welcome back
          </p>
          <h1 className="mt-2 font-display text-4xl text-espresso">
            Sign in to Twiggy Genie
          </h1>
          <p className="mt-2 text-sm text-espresso/70">
            Access your saved dietary preferences and order profile.
          </p>

          {serverError && (
            <div
              role="alert"
              className="mt-5 rounded-xl border border-[#B83B32]/30 bg-[#B83B32]/10 px-4 py-3 text-sm text-[#B83B32]"
            >
              {serverError}
            </div>
          )}

          <form onSubmit={handleSubmit(onSubmit)} className="mt-6 space-y-4">
            <div>
              <label
                htmlFor="email"
                className="mb-1.5 block text-sm font-semibold text-espresso"
              >
                Email
              </label>
              <input
                id="email"
                type="email"
                autoComplete="email"
                className="h-12 w-full rounded-xl border border-oat bg-porcelain/50 px-4 text-sm text-espresso focus:border-coral focus:outline-none"
                placeholder="you@example.com"
                {...register("email")}
              />
              {errors.email && (
                <p className="mt-1 text-xs text-[#B83B32]">
                  {errors.email.message}
                </p>
              )}
            </div>

            <div>
              <label
                htmlFor="password"
                className="mb-1.5 block text-sm font-semibold text-espresso"
              >
                Password
              </label>
              <input
                id="password"
                type="password"
                autoComplete="current-password"
                className="h-12 w-full rounded-xl border border-oat bg-porcelain/50 px-4 text-sm text-espresso focus:border-coral focus:outline-none"
                placeholder="••••••••"
                {...register("password")}
              />
              {errors.password && (
                <p className="mt-1 text-xs text-[#B83B32]">
                  {errors.password.message}
                </p>
              )}
            </div>

            <Button
              type="submit"
              disabled={isSubmitting}
              className="w-full"
            >
              {isSubmitting ? "Signing in…" : "Log in"}
            </Button>
          </form>

          <p className="mt-6 text-center text-sm text-espresso/70">
            New to Twiggy Genie?{" "}
            <Link to="/signup" className="font-semibold text-coral underline">
              Create an account
            </Link>
          </p>
        </div>
      </section>
    </main>
  );
}

