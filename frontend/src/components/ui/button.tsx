import type { ButtonHTMLAttributes } from "react";
import { cn } from "@/lib/utils";

type ButtonVariant =
  | "primary"
  | "secondary"
  | "outline"
  | "ghost";

interface ButtonProps
  extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
}

export function Button({
  variant = "primary",
  className,
  children,
  ...props
}: ButtonProps) {
  const variants: Record<ButtonVariant, string> = {
    primary: "bg-coral text-white hover:bg-[#AD4029]",
    secondary: "bg-espresso text-white hover:bg-[#403330]",
    outline:
      "border border-oat bg-transparent text-espresso hover:bg-oat/40",
    ghost: "bg-transparent text-espresso hover:bg-oat/50",
  };

  return (
    <button
      className={cn(
        "inline-flex min-h-11 items-center justify-center",
        "rounded-xl px-5 py-3",
        "font-semibold text-sm",
        "transition-colors duration-200",
        "focus-visible:outline-2",
        "focus-visible:outline-offset-2",
        "focus-visible:outline-coral",
        "disabled:cursor-not-allowed disabled:opacity-50",
        variants[variant],
        className
      )}
      {...props}
    >
      {children}
    </button>
  );
}

