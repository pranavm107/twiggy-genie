import { useState } from "react";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { Link, useNavigate } from "react-router-dom";
import { z } from "zod";
import { Navbar } from "@/components/navigation/navbar";
import { Button } from "@/components/ui/button";
import { ApiError } from "@/services/api-client";
import { registerUser } from "@/services/auth-service";

const signupSchema = z.object({
  display_name: z.string().trim().min(1, "Enter your display name.").max(120),
  email: z.string().trim().email("Enter a valid email address."),
  password: z
    .string()
    .min(8, "Password must be at least 8 characters.")
    .regex(/[A-Z]/, "Include at least one uppercase letter.")
    .regex(/[a-z]/, "Include at least one lowercase letter.")
    .regex(/[0-9]/, "Include at least one number."),
});

type SignupFormValues = z.infer<typeof signupSchema>;

export function SignupPage() {
  const navigate = useNavigate();
  const [serverError, setServerError] = useState<string | null>(null);

  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<SignupFormValues>({
    resolver: zodResolver(signupSchema),
  });

  async function onSubmit(values: SignupFormValues) {
    setServerError(null);
    try {
      await registerUser(values);
      navigate("/profile?onboarding=1", { replace: true });
    } catch (err) {
      setServerError(
        err instanceof ApiError
          ? err.message
          : "Unable to create account right now."
      );
    }
  }

  return (
    <main className="min-h-screen bg-porcelain">
      <Navbar />
      <section className="container flex min-h-[calc(100vh-80px)] items-center justify-center py-12">
        <div className="w-full max-w-md rounded-[24px] border border-oat bg-[#FFFCF7] p-8 shadow-sm">
          <p className="text-xs font-semibold uppercase tracking-widest text-coral">
            Join Twiggy Genie
          </p>
          <h1 className="mt-2 font-display text-4xl text-espresso">
            Create your account
          </h1>
          <p className="mt-2 text-sm text-espresso/70">
            Set your dietary and allergen preferences once, enforced across every order.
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
                htmlFor="display_name"
                className="mb-1.5 block text-sm font-semibold text-espresso"
              >
                Display name
              </label>
              <input
                id="display_name"
                type="text"
                autoComplete="name"
                className="h-12 w-full rounded-xl border border-oat bg-porcelain/50 px-4 text-sm text-espresso focus:border-coral focus:outline-none"
                placeholder="Aarav Sharma"
                {...register("display_name")}
              />
              {errors.display_name && (
                <p className="mt-1 text-xs text-[#B83B32]">
                  {errors.display_name.message}
                </p>
              )}
            </div>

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
                autoComplete="new-password"
                className="h-12 w-full rounded-xl border border-oat bg-porcelain/50 px-4 text-sm text-espresso focus:border-coral focus:outline-none"
                placeholder="Min 8 chars, upper, lower & digit"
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
              {isSubmitting ? "Creating account…" : "Get started"}
            </Button>
          </form>

          <p className="mt-6 text-center text-sm text-espresso/70">
            Already have an account?{" "}
            <Link to="/login" className="font-semibold text-coral underline">
              Log in
            </Link>
          </p>
        </div>
      </section>
    </main>
  );
}

