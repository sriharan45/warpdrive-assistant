import { useState } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import { Eye, EyeOff, Loader2, Shield } from "lucide-react";
import { useForm } from "react-hook-form";
import { Link, Navigate, useNavigate } from "react-router-dom";
import { z } from "zod";
import { useAuth } from "@/app/AuthContext";
import { BrandMark } from "@/components/BrandMark";
import { ErrorBanner } from "@/components/StateFeedback";
import { ThemeToggle } from "@/components/ThemeToggle";
import { Button, Card, Input, Label } from "@/components/ui";
import { getFriendlyErrorMessage } from "@/services/apiClient";
import { authService } from "@/services/authService";

const adminLoginSchema = z.object({
  email: z.string().trim().email("Enter a valid administrator email address."),
  password: z.string().min(1, "Password is required."),
});

type AdminLoginValues = z.infer<typeof adminLoginSchema>;

export function AdminLoginPage() {
  const navigate = useNavigate();
  const { user, setAuthenticatedUser, sessionExpiredNotice, clearSessionNotice } = useAuth();
  const [showPassword, setShowPassword] = useState(false);
  const [serverError, setServerError] = useState<string | null>(null);

  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<AdminLoginValues>({
    resolver: zodResolver(adminLoginSchema),
  });

  if (user) {
    return <Navigate to={user.role === "admin" ? "/admin/overview" : "/employee/chat"} replace />;
  }

  const onSubmit = async (values: AdminLoginValues) => {
    setServerError(null);
    clearSessionNotice();
    try {
      const res = await authService.login(values.email, values.password);
      if (res.user.role !== "admin") {
        await authService.logout();
        setServerError(
          "This account does not have administrator privileges. Please use the Employee Login portal.",
        );
        return;
      }
      setAuthenticatedUser(res.user);
      navigate("/admin/overview", { replace: true });
    } catch (err) {
      setServerError(getFriendlyErrorMessage(err, "Unable to sign in."));
    }
  };

  return (
    <div className="flex min-h-screen flex-col bg-background">
      <header className="flex items-center justify-between border-b border-border px-4 py-3.5 sm:px-6">
        <div className="flex flex-col items-start gap-1">
          <BrandMark to="/" />
          <Link
            to="/"
            className="inline-flex items-center rounded-sm text-xs font-medium text-muted-foreground transition-colors duration-200 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/50 focus-visible:ring-offset-2 focus-visible:ring-offset-background"
          >
            ← Back to Home
          </Link>
        </div>
        <div className="flex items-center gap-2">
          <ThemeToggle />
          <Link to="/login/employee" className="text-sm font-medium text-muted-foreground hover:text-foreground">
            Employee Login
          </Link>
        </div>
      </header>

      <main className="flex flex-1 items-center justify-center p-4">
        <Card className="w-full max-w-md p-6 sm:p-8">
          <div className="mb-6 flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-primary/15 text-primary">
              <Shield className="h-5 w-5" aria-hidden="true" />
            </div>
            <div>
              <h1 className="text-xl font-bold text-foreground">Administrator Login</h1>
              <p className="text-xs text-muted-foreground">Manage documents, employees, feedback, and usage.</p>
            </div>
          </div>

          {(sessionExpiredNotice || serverError) && (
            <ErrorBanner
              title="Authentication notice"
              message={serverError || sessionExpiredNotice || ""}
              className="mb-5"
            />
          )}

          <form onSubmit={handleSubmit(onSubmit)} className="space-y-4" noValidate>
            <div className="space-y-1.5">
              <Label htmlFor="admin-email">Email address</Label>
              <Input
                id="admin-email"
                type="email"
                autoComplete="email"
                placeholder="admin@company.com"
                {...register("email")}
              />
              {errors.email && <p className="text-xs text-destructive">{errors.email.message}</p>}
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="admin-password">Password</Label>
              <div className="relative">
                <Input
                  id="admin-password"
                  type={showPassword ? "text" : "password"}
                  autoComplete="current-password"
                  placeholder="Enter administrator password"
                  className="pr-10"
                  {...register("password")}
                />
                <button
                  type="button"
                  onClick={() => setShowPassword((prev) => !prev)}
                  aria-label={showPassword ? "Hide password" : "Show password"}
                  className="absolute inset-y-0 right-0 flex items-center px-3 text-muted-foreground hover:text-foreground"
                >
                  {showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                </button>
              </div>
              {errors.password && <p className="text-xs text-destructive">{errors.password.message}</p>}
            </div>

            <Button type="submit" className="w-full" disabled={isSubmitting}>
              {isSubmitting && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}
              Sign In to Admin Console
            </Button>
          </form>

          <p className="mt-6 text-center text-xs text-muted-foreground">
            Looking for company policy answers?{" "}
            <Link to="/login/employee" className="font-medium text-primary hover:underline">
              Switch to Employee Login
            </Link>
          </p>
        </Card>
      </main>
    </div>
  );
}
