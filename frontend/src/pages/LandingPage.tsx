import {
  BookOpenCheck,
  CheckCircle2,
  FileSearch,
  Lock,
  ShieldCheck,
  Sparkles,
  UserCheck,
} from "lucide-react";
import { Link } from "react-router-dom";
import { BrandMark } from "@/components/BrandMark";
import { ThemeToggle } from "@/components/ThemeToggle";
import { Badge, Card } from "@/components/ui";
import { cn } from "@/utils/cn";

export function LandingPage() {
  return (
    <div className="min-h-screen bg-background text-foreground">
      {/* Header Navigation */}
      <header className="sticky top-0 z-40 border-b border-border/80 bg-background/85 backdrop-blur-md">
        <div className="mx-auto flex max-w-6xl items-center justify-between px-4 py-3.5 sm:px-6">
          <BrandMark to="/" />
          <nav aria-label="Main navigation" className="hidden items-center gap-6 text-sm text-muted-foreground md:flex">
            <a href="#features" className="hover:text-foreground">
              Features
            </a>
            <a href="#how-it-works" className="hover:text-foreground">
              How it works
            </a>
            <a href="#privacy-security" className="hover:text-foreground">
              Privacy &amp; Security
            </a>
          </nav>
          <div className="flex items-center gap-2 sm:gap-3">
            <ThemeToggle />
            <Link
              to="/login/employee"
              className={cn(
                "inline-flex h-8 items-center justify-center rounded-md border px-3 text-xs font-semibold",
                "border-purple-200 bg-purple-50 text-purple-700 shadow-sm",
                "transition-all duration-200 ease-out hover:border-purple-400 hover:bg-purple-100 hover:text-purple-800 hover:shadow-md",
                "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-purple-500/60 focus-visible:ring-offset-2 focus-visible:ring-offset-background",
                "dark:border-purple-500/40 dark:bg-purple-950/50 dark:text-purple-200 dark:hover:border-purple-400/70 dark:hover:bg-purple-900/60 dark:hover:text-purple-100",
              )}
            >
              Employee Login
            </Link>
            <Link
              to="/login/admin"
              className={cn(
                "inline-flex h-8 items-center justify-center rounded-md border px-3 text-xs font-medium",
                "border-slate-200 bg-white text-slate-700 shadow-xs",
                "transition-all duration-200 ease-out hover:border-slate-400 hover:bg-slate-100 hover:text-slate-900 hover:shadow-md",
                "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-slate-400/70 focus-visible:ring-offset-2 focus-visible:ring-offset-background",
                "dark:border-slate-700 dark:bg-slate-900/90 dark:text-slate-200 dark:hover:border-slate-500 dark:hover:bg-slate-800 dark:hover:text-white",
              )}
            >
              Admin Login
            </Link>
          </div>
        </div>
      </header>

      {/* Hero Section */}
      <main>
        <section className="relative overflow-hidden border-b border-border bg-gradient-to-b from-indigo-50/70 via-background to-background py-16 dark:from-indigo-950/25 sm:py-24">
          <div className="mx-auto max-w-5xl px-4 text-center sm:px-6">
            <Badge className="mb-5 px-3 py-1 text-xs">
              <Sparkles className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
              Enterprise RAG Knowledge Assistant
            </Badge>
            <h1 className="mx-auto max-w-3xl text-3xl font-bold tracking-tight text-foreground sm:text-5xl sm:leading-tight">
              Instant answers from approved company documents, backed by verifiable citations.
            </h1>
            <p className="mx-auto mt-5 max-w-2xl text-base text-muted-foreground sm:text-lg">
              WarpDrive Assistant connects your organization&apos;s internal handbooks, HR policies, and IT runbooks to a citation-first assistant. Every answer links straight to the supporting document excerpt—and refuses clearly when evidence is absent.
            </p>
            <p className="mt-6 text-xs text-muted-foreground">
              Access is invitation-only via manual administrator approval. Public self-registration is disabled.
            </p>
          </div>
        </section>

        {/* Key Features */}
        <section id="features" className="mx-auto max-w-6xl px-4 py-16 sm:px-6">
          <div className="mb-10 max-w-2xl">
            <h2 className="text-2xl font-bold tracking-tight text-foreground sm:text-3xl">
              Built for trustworthy workplace knowledge retrieval
            </h2>
            <p className="mt-2 text-sm text-muted-foreground sm:text-base">
              Designed cleanly around document provenance, strict role isolation, and administrative visibility.
            </p>
          </div>
          <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-4">
            <Card className="p-5 transition-shadow hover:shadow-md">
              <div className="mb-3 flex h-10 w-10 items-center justify-center rounded-lg bg-primary/10 text-primary">
                <FileSearch className="h-5 w-5" aria-hidden="true" />
              </div>
              <h3 className="font-semibold text-foreground">Semantic Policy Search</h3>
              <p className="mt-1.5 text-sm text-muted-foreground">
                Indexes PDF, DOCX, and TXT handbooks into searchable vector chunks preserving headings and page numbers.
              </p>
            </Card>
            <Card className="p-5 transition-shadow hover:shadow-md">
              <div className="mb-3 flex h-10 w-10 items-center justify-center rounded-lg bg-primary/10 text-primary">
                <BookOpenCheck className="h-5 w-5" aria-hidden="true" />
              </div>
              <h3 className="font-semibold text-foreground">Verifiable Source Citations</h3>
              <p className="mt-1.5 text-sm text-muted-foreground">
                Every factual reply separates answer text from interactive citation cards linking directly to supporting excerpts.
              </p>
            </Card>
            <Card className="p-5 transition-shadow hover:shadow-md">
              <div className="mb-3 flex h-10 w-10 items-center justify-center rounded-lg bg-primary/10 text-primary">
                <UserCheck className="h-5 w-5" aria-hidden="true" />
              </div>
              <h3 className="font-semibold text-foreground">Approval &amp; Activation Codes</h3>
              <p className="mt-1.5 text-sm text-muted-foreground">
                Administrators approve employees manually and issue single-use, hash-protected onboarding activation codes.
              </p>
            </Card>
            <Card className="p-5 transition-shadow hover:shadow-md">
              <div className="mb-3 flex h-10 w-10 items-center justify-center rounded-lg bg-primary/10 text-primary">
                <ShieldCheck className="h-5 w-5" aria-hidden="true" />
              </div>
              <h3 className="font-semibold text-foreground">Administrative Governance</h3>
              <p className="mt-1.5 text-sm text-muted-foreground">
                Inspect documents, re-index updates, monitor answer feedback, audit conversations, and track real latency metrics.
              </p>
            </Card>
          </div>
        </section>

        {/* How It Works */}
        <section id="how-it-works" className="border-y border-border bg-muted/40 py-16">
          <div className="mx-auto max-w-6xl px-4 sm:px-6">
            <h2 className="text-2xl font-bold tracking-tight text-foreground sm:text-3xl">How WarpDrive Assistant works</h2>
            <div className="mt-8 grid gap-6 md:grid-cols-3">
              <Card className="p-6">
                <span className="text-xs font-semibold uppercase tracking-wider text-primary">Step 01</span>
                <h3 className="mt-2 text-lg font-semibold text-foreground">Upload &amp; Approve</h3>
                <p className="mt-2 text-sm text-muted-foreground">
                  Administrators upload internal PDF/DOCX/TXT documents and approve authorized employee emails with one-time activation codes.
                </p>
              </Card>
              <Card className="p-6">
                <span className="text-xs font-semibold uppercase tracking-wider text-primary">Step 02</span>
                <h3 className="mt-2 text-lg font-semibold text-foreground">Activate Secure Access</h3>
                <p className="mt-2 text-sm text-muted-foreground">
                  Employees enter their approved email, verify the one-time activation code, set a strong password, and enter the assistant portal.
                </p>
              </Card>
              <Card className="p-6">
                <span className="text-xs font-semibold uppercase tracking-wider text-primary">Step 03</span>
                <h3 className="mt-2 text-lg font-semibold text-foreground">Ask &amp; Verify Evidence</h3>
                <p className="mt-2 text-sm text-muted-foreground">
                  The assistant retrieves relevant excerpts, synthesizes grounded answers with citations, or declines cleanly when evidence is missing.
                </p>
              </Card>
            </div>
          </div>
        </section>

        {/* Privacy & Security */}
        <section id="privacy-security" className="mx-auto max-w-6xl px-4 py-16 sm:px-6">
          <div className="grid gap-8 lg:grid-cols-2 lg:items-center">
            <div>
              <div className="mb-3 inline-flex items-center gap-2 text-sm font-medium text-primary">
                <Lock className="h-4 w-4" aria-hidden="true" />
                Privacy &amp; Security Architecture
              </div>
              <h2 className="text-2xl font-bold tracking-tight text-foreground sm:text-3xl">
                Server-enforced permissions and honest audit retention
              </h2>
              <p className="mt-3 text-sm text-muted-foreground sm:text-base">
                All authorization, rate limiting, credential storage, and document retrieval happen strictly on the backend API. Browser sessions keep short-lived access tokens strictly in memory paired with HttpOnly refresh cookies.
              </p>
            </div>
            <Card className="space-y-3 p-6">
              {[
                "No public registration: only admin-approved accounts can activate access.",
                "Employee isolation: users can only read, rename, or hide their own conversations.",
                "Transparent soft-delete retention: deleting a chat hides it from employee history while preserving audit records for authorized admin review.",
                "Untrusted document hardening: uploaded document excerpts are sanitized against prompt injection before context assembly.",
              ].map((item) => (
                <div key={item} className="flex items-start gap-2.5 text-sm text-foreground">
                  <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600 dark:text-emerald-400" aria-hidden="true" />
                  <span>{item}</span>
                </div>
              ))}
            </Card>
          </div>
        </section>
      </main>

      <footer className="border-t border-border bg-card py-6">
        <div className="mx-auto max-w-6xl px-4 text-center text-xs text-muted-foreground sm:px-6">
          <p>Grounded Enterprise Knowledge Portal — Invitation-Only Workplace Assistant</p>
        </div>
      </footer>
    </div>
  );
}
