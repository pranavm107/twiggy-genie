import { cn } from "@/lib/utils";

interface BrandProps {
  compact?: boolean;
  className?: string;
}

export function Brand({
  compact = false,
  className,
}: BrandProps) {
  return (
    <div className={cn("flex items-center gap-3", className)}>
      <div className="flex size-10 items-center justify-center rounded-xl bg-coral">
        <span className="font-display text-2xl text-white">
          T
        </span>
      </div>

      {!compact && (
        <div className="leading-tight">
          <div className="font-display text-2xl">
            Twiggy Genie
          </div>
          <div className="text-[10px] font-medium tracking-wide text-espresso/60">
            INTELLIGENT FOOD DISCOVERY
          </div>
        </div>
      )}
    </div>
  );
}

