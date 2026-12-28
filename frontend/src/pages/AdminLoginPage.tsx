import { useState, type FormEvent } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import { Eye, EyeOff, KeyRound, Loader2, Shield } from "lucide-react";
import { useForm } from "react-hook-form";
import { Link, Navigate, useNavigate } from "react-router-dom";
import { z } from "zod";
import { useAuth } from "@/app/AuthContext";
import { LoginHeader } from "@/components/LoginHeader";
import { ErrorBanner } from "@/components/StateFeedback";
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
  const [mfaChallengeToken, setMfaChallengeToken] = useState<string | null>(null);
  const [mfaCode, setMfaCode] = useState("");
  const [mfaSubmitting, setMfaSubmitting] = useState(false);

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
      if (res.mfa_required && res.mfa_challenge_token) {
        setMfaChallengeToken(res.mfa_challenge_token);
        setMfaCode("");
        return;
      }
      if (!res.user || res.user.role !== "admin") {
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

  const onVerifyMfa = async (e: FormEvent) => {
    e.preventDefault();
    if (!mfaChallengeToken || !mfaCode.trim()) return;
    setServerError(null);
    setMfaSubmitting(true);
    try {
      const res = await authService.verifyMfa(mfaChallengeToken, mfaCode.trim());
      if (!res.user || res.user.role !== "admin") {
        await authService.logout();
        setServerError("This account does not have administrator privileges.");
        setMfaChallengeToken(null);
        return;
      }
      setAuthenticatedUser(res.user);
      navigate("/admin/overview", { replace: true });
    } catch (err) {
      setServerError(getFriendlyErrorMessage(err, "Invalid authenticator or recovery code."));
    } finally {
      setMfaSubmitting(false);
    }
  };

  return (
    <div className="flex min-h-screen flex-col bg-background">
      <LoginHeader alternateLoginTo="/login/employee" alternateLoginLabel="Employee Login" />

      <main className="flex flex-1 items-center justify-center px-4 pb-8 pt-4 sm:px-6">
        <Card className="w-full max-w-md p-6 sm:p-8">
          <div className="mb-6 flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-primary/15 text-primary">
              {mfaChallengeToken ? (
                <KeyRound className="h-5 w-5" aria-hidden="true" />
              ) : (
                <Shield className="h-5 w-5" aria-hidden="true" />
              )}
            </div>
            <div>
              <h1 className="text-xl font-bold text-foreground">
                {mfaChallengeToken ? "Administrator MFA Verification" : "Administrator Login"}
              </h1>
              <p className="text-xs text-muted-foreground">
                {mfaChallengeToken
                  ? "Enter your 6-digit authenticator code or one-time recovery code."
                  : "Manage documents, employees, feedback, and usage."}
              </p>
            </div>
          </div>

          {(sessionExpiredNotice || serverError) && (
            <ErrorBanner
              title="Authentication notice"
              message={serverError || sessionExpiredNotice || ""}
              className="mb-5"
            />
          )}

          {mfaChallengeToken ? (
            <form key="admin-mfa-challenge" onSubmit={onVerifyMfa} className="space-y-4" noValidate>
              <div className="space-y-1.5">
                <Label htmlFor="admin-mfa-code">Authenticator or Recovery Code</Label>
                <Input
                  id="admin-mfa-code"
                  type="text"
                  autoComplete="one-time-code"
                  placeholder="123456 or XXXX-XXXX"
                  value={mfaCode}
                  onChange={(e) => setMfaCode(e.target.value)}
                  required
                />
              </div>

              <Button type="submit" className="w-full" disabled={mfaSubmitting || !mfaCode.trim()}>
                {mfaSubmitting && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}
                Verify MFA Code
              </Button>

              <Button
                type="button"
                variant="outline"
                className="w-full"
                onClick={() => {
                  setMfaChallengeToken(null);
                  setMfaCode("");
                  setServerError(null);
                }}
              >
                Back to Password Login
              </Button>
            </form>
          ) : (
            <form key="admin-password-login" onSubmit={handleSubmit(onSubmit)} className="space-y-4" noValidate>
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
          )}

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
