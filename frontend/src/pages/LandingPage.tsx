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

const NAV_LOGIN_BUTTON_CLASS = cn(
  "inline-flex h-8 shrink-0 items-center justify-center whitespace-nowrap rounded-md border px-3 text-xs font-semibold",
  "border-purple-200 bg-purple-50 text-purple-700 shadow-sm",
  "transition-all duration-200 ease-out hover:border-purple-400 hover:bg-purple-100 hover:text-purple-800 hover:shadow-md",
  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-purple-500/60 focus-visible:ring-offset-2 focus-visible:ring-offset-background",
  "dark:border-purple-500/40 dark:bg-purple-950/50 dark:text-purple-200 dark:hover:border-purple-400/70 dark:hover:bg-purple-900/60 dark:hover:text-purple-100",
);

export function LandingPage() {
  return (
    <div className="min-h-screen bg-background text-foreground">
      {/* Header Navigation */}
      <header className="sticky top-0 z-40 border-b border-border/90 bg-card/90 backdrop-blur-md shadow-[0_1px_2px_0_rgb(15_23_42/0.04)] dark:border-border/80 dark:bg-background/85 dark:shadow-none">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-x-3 gap-y-2 px-4 py-3.5 sm:px-6">
          <BrandMark to="/" />
          <nav aria-label="Main navigation" className="hidden items-center gap-6 text-sm text-muted-foreground md:flex">
            <a href="#features" className="transition-colors hover:text-foreground">
              Features
            </a>
            <a href="#how-it-works" className="transition-colors hover:text-foreground">
              How it works
            </a>
            <a href="#privacy-security" className="transition-colors hover:text-foreground">
              Privacy &amp; Security
            </a>
          </nav>
          <div className="ml-auto flex items-center gap-2 sm:gap-3">
            <ThemeToggle />
            <Link to="/login/employee" className={NAV_LOGIN_BUTTON_CLASS}>
              Employee Login
            </Link>
            <Link to="/login/admin" className={NAV_LOGIN_BUTTON_CLASS}>
              Admin Login
            </Link>
          </div>
        </div>
      </header>

      {/* Hero Section */}
      <main>
        <section className="relative overflow-hidden border-b border-border bg-gradient-to-b from-indigo-50/90 via-indigo-50/35 to-background py-14 dark:from-indigo-950/25 dark:via-background dark:to-background sm:py-20">
          <div className="mx-auto max-w-4xl px-4 text-center sm:px-6">
            <Badge className="mb-5 px-3 py-1 text-xs">
              <Sparkles className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
              Enterprise RAG Knowledge Assistant
            </Badge>
            <h1 className="mx-auto max-w-3xl text-3xl font-bold tracking-tight text-foreground sm:text-4xl lg:text-[2.75rem] lg:leading-[1.15]">
              Welcome! I&apos;m your WarpDrive Knowledge Assistant.
            </h1>
            <div className="mx-auto mt-6 max-w-2xl space-y-4 text-base leading-relaxed text-muted-foreground sm:text-lg">
              <p>
                I&apos;m here to help you find answers to your questions about WarpDrive&apos;s internal policies, employee handbooks, HR guidelines, and IT procedures.
              </p>
              <p>
                Whether you have questions about leave policies, company rules, employee benefits, or IT support, just ask me! I&apos;ll provide clear, reliable answers based on approved company documents, along with references to the relevant sources.
              </p>
            </div>
            <p className="mx-auto mt-7 max-w-xl text-sm font-semibold tracking-tight text-primary sm:text-base">
              Your questions. Your company&apos;s knowledge. Clear and trusted answers.
            </p>
            <p className="mx-auto mt-4 max-w-xl text-xs leading-relaxed text-muted-foreground">
              Access is invitation-only and requires administrator approval. Public self-registration is disabled.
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
              <div className="mb-3 flex h-10 w-10 items-center justify-center rounded-lg bg-primary/10 text-primary ring-1 ring-primary/15">
                <FileSearch className="h-5 w-5" aria-hidden="true" />
              </div>
              <h3 className="font-semibold text-foreground">Semantic Policy Search</h3>
              <p className="mt-1.5 text-sm text-muted-foreground">
                Indexes PDF, DOCX, and TXT handbooks into searchable vector chunks preserving headings and page numbers.
              </p>
            </Card>
            <Card className="p-5 transition-shadow hover:shadow-md">
              <div className="mb-3 flex h-10 w-10 items-center justify-center rounded-lg bg-primary/10 text-primary ring-1 ring-primary/15">
                <BookOpenCheck className="h-5 w-5" aria-hidden="true" />
              </div>
              <h3 className="font-semibold text-foreground">Verifiable Source Citations</h3>
              <p className="mt-1.5 text-sm text-muted-foreground">
                Every factual reply separates answer text from interactive citation cards linking directly to supporting excerpts.
              </p>
            </Card>
            <Card className="p-5 transition-shadow hover:shadow-md">
              <div className="mb-3 flex h-10 w-10 items-center justify-center rounded-lg bg-primary/10 text-primary ring-1 ring-primary/15">
                <UserCheck className="h-5 w-5" aria-hidden="true" />
              </div>
              <h3 className="font-semibold text-foreground">Approval &amp; Activation Codes</h3>
              <p className="mt-1.5 text-sm text-muted-foreground">
                Administrators approve employees manually and issue single-use, hash-protected onboarding activation codes.
              </p>
            </Card>
            <Card className="p-5 transition-shadow hover:shadow-md">
              <div className="mb-3 flex h-10 w-10 items-center justify-center rounded-lg bg-primary/10 text-primary ring-1 ring-primary/15">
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
        <section id="how-it-works" className="border-y border-border bg-secondary/55 py-16 dark:bg-muted/40">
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
