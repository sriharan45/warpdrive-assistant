import { Sparkles } from "lucide-react";
import { Link } from "react-router-dom";
import { cn } from "@/utils/cn";

export function BrandMark({
  to = "/",
  compact = false,
  className,
}: {
  to?: string;
  compact?: boolean;
  className?: string;
}) {
  return (
    <Link
      to={to}
      className={cn("inline-flex items-center gap-2.5 font-semibold tracking-tight text-foreground", className)}
    >
      <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-gradient-to-br from-indigo-600 to-violet-600 text-white shadow-sm">
        <Sparkles className="h-4 w-4" aria-hidden="true" />
      </span>
      {!compact && (
        <span className="text-base leading-none">
          WarpDrive <span className="font-normal text-muted-foreground">Assistant</span>
        </span>
      )}
    </Link>
  );
}
