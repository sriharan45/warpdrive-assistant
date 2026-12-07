import { Link } from "react-router-dom";
import { BrandMark } from "@/components/BrandMark";
import { ThemeToggle } from "@/components/ThemeToggle";

interface LoginHeaderProps {
  alternateLoginTo: string;
  alternateLoginLabel: string;
}

/**
 * Shared top navigation and secondary back-navigation bar for Admin and Employee login pages.
 */
export function LoginHeader({ alternateLoginTo, alternateLoginLabel }: LoginHeaderProps) {
  return (
    <div className="w-full">
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-border bg-card/90 px-4 py-3.5 backdrop-blur-md dark:bg-background sm:px-6">
        <BrandMark to="/" />
        <div className="ml-auto flex shrink-0 items-center gap-2 sm:gap-3">
          <ThemeToggle />
          <Link
            to={alternateLoginTo}
            className="whitespace-nowrap rounded-md px-2 py-1 text-sm font-medium text-muted-foreground transition-colors duration-200 hover:text-foreground"
          >
            {alternateLoginLabel}
          </Link>
        </div>
      </header>

      <nav aria-label="Breadcrumb" className="px-4 pt-3.5 sm:px-6 sm:pt-4">
        <Link
          to="/"
          className="-ml-2.5 inline-flex items-center rounded-md px-2.5 py-1.5 text-sm font-medium text-muted-foreground transition-colors duration-200 hover:bg-accent/70 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/50 focus-visible:ring-offset-2 focus-visible:ring-offset-background"
        >
          ← Back to Home
        </Link>
      </nav>
    </div>
  );
}
