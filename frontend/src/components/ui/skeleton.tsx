export function CardSkeleton({ count = 3 }: { count?: number }) {
  return (
    <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-3">
      {Array.from({ length: count }).map((_, idx) => (
        <div
          key={idx}
          className="h-44 animate-pulse rounded-[20px] border border-oat bg-oat/40 p-5"
        />
      ))}
    </div>
  );
}

export function EmptyState({
  title,
  description,
  action,
}: {
  title: string;
  description: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="rounded-[20px] border border-oat bg-[#FFFCF7] p-8 text-center">
      <h2 className="font-display text-2xl text-espresso">{title}</h2>
      <p className="mx-auto mt-2 max-w-md text-sm text-espresso/65">
        {description}
      </p>
      {action && <div className="mt-5">{action}</div>}
    </div>
  );
}

