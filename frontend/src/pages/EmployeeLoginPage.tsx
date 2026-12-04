import { useState } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import { ArrowLeft, Eye, EyeOff, KeyRound, Loader2, Mail, ShieldAlert } from "lucide-react";
import { useForm } from "react-hook-form";
import { Link, Navigate, useNavigate } from "react-router-dom";
import { z } from "zod";
import { useAuth } from "@/app/AuthContext";
import { BrandMark } from "@/components/BrandMark";
import { AccessDeniedCard, ErrorBanner } from "@/components/StateFeedback";
import { ThemeToggle } from "@/components/ThemeToggle";
import { Button, Card, Input, Label } from "@/components/ui";
import { getFriendlyErrorMessage } from "@/services/apiClient";
import { authService } from "@/services/authService";
import type { EmployeeEmailCheckStatus } from "@/types/api";

const step1Schema = z.object({
  email: z.string().trim().email("Enter a valid work email address."),
});

const passwordLoginSchema = z.object({
  password: z.string().min(1, "Enter your password."),
});

const activationSchema = z
  .object({
    activation_code: z.string().trim().min(6, "Enter the one-time activation code."),
    full_name: z.string().trim().min(1, "Enter your full name."),
    password: z
      .string()
      .min(10, "Password must be at least 10 characters.")
      .max(128, "Password must not exceed 128 characters.")
      .regex(/[A-Za-z]/, "Password must contain at least one letter.")
      .regex(/\d/, "Password must contain at least one number."),
    confirm_password: z.string().min(1, "Confirm your password."),
  })
  .refine((data) => data.password === data.confirm_password, {
    message: "Passwords do not match.",
    path: ["confirm_password"],
  });

export function EmployeeLoginPage() {
  const navigate = useNavigate();
  const { user, setAuthenticatedUser, sessionExpiredNotice, clearSessionNotice } = useAuth();

  const [stepStatus, setStepStatus] = useState<"email" | EmployeeEmailCheckStatus>("email");
  const [checkedEmail, setCheckedEmail] = useState("");
  const [serverError, setServerError] = useState<string | null>(null);
  const [showPassword, setShowPassword] = useState(false);

  const emailForm = useForm<z.infer<typeof step1Schema>>({
    resolver: zodResolver(step1Schema),
  });
  const passwordForm = useForm<z.infer<typeof passwordLoginSchema>>({
    resolver: zodResolver(passwordLoginSchema),
  });
  const activationForm = useForm<z.infer<typeof activationSchema>>({
    resolver: zodResolver(activationSchema),
  });

  if (user) {
    return <Navigate to={user.role === "admin" ? "/admin/overview" : "/employee/chat"} replace />;
  }

  const handleCheckEmail = async (values: z.infer<typeof step1Schema>) => {
    setServerError(null);
    clearSessionNotice();
    try {
      const res = await authService.checkEmployeeEmail(values.email);
      setCheckedEmail(res.email);
      setStepStatus(res.status);
    } catch (err) {
      setServerError(getFriendlyErrorMessage(err, "Unable to verify email approval status."));
    }
  };

  const handlePasswordLogin = async (values: z.infer<typeof passwordLoginSchema>) => {
    setServerError(null);
    try {
      const res = await authService.login(checkedEmail, values.password);
      setAuthenticatedUser(res.user);
      navigate(res.user.role === "admin" ? "/admin/overview" : "/employee/chat", { replace: true });
    } catch (err) {
      setServerError(getFriendlyErrorMessage(err, "Invalid email or password."));
    }
  };

  const handleActivate = async (values: z.infer<typeof activationSchema>) => {
    setServerError(null);
    try {
      const res = await authService.activateEmployee({
        email: checkedEmail,
        activation_code: values.activation_code,
        full_name: values.full_name,
        password: values.password,
      });
      setAuthenticatedUser(res.user);
      navigate("/employee/chat", { replace: true });
    } catch (err) {
      setServerError(getFriendlyErrorMessage(err, "Unable to activate account."));
    }
  };

  const resetToEmailStep = () => {
    setStepStatus("email");
    setServerError(null);
    emailForm.reset({ email: "" });
    passwordForm.reset();
    activationForm.reset();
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
          <Link to="/login/admin" className="text-sm font-medium text-muted-foreground hover:text-foreground">
            Admin Login
          </Link>
        </div>
      </header>

      <main className="flex flex-1 items-center justify-center p-4">
        <Card className="w-full max-w-md p-6 sm:p-8">
          <div className="mb-6 flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-primary/15 text-primary">
              {stepStatus === "pending_activation" ? (
                <KeyRound className="h-5 w-5" aria-hidden="true" />
              ) : (
                <Mail className="h-5 w-5" aria-hidden="true" />
              )}
            </div>
            <div>
              <h1 className="text-xl font-bold text-foreground">
                {stepStatus === "pending_activation" ? "Activate Employee Account" : "Employee Sign In"}
              </h1>
              <p className="text-xs text-muted-foreground">
                {stepStatus === "email"
                  ? "Enter your approved work email to continue."
                  : checkedEmail}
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

          {stepStatus === "email" && (
            <form onSubmit={emailForm.handleSubmit(handleCheckEmail)} className="space-y-4" noValidate>
              <div className="space-y-1.5">
                <Label htmlFor="emp-email">Work email address</Label>
                <Input
                  id="emp-email"
                  type="email"
                  autoComplete="email"
                  placeholder="name@company.com"
                  {...emailForm.register("email")}
                />
                {emailForm.formState.errors.email && (
                  <p className="text-xs text-destructive">{emailForm.formState.errors.email.message}</p>
                )}
              </div>
              <Button type="submit" className="w-full" disabled={emailForm.formState.isSubmitting}>
                {emailForm.formState.isSubmitting && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}
                Continue
              </Button>
            </form>
          )}

          {(stepStatus === "not_approved" || stepStatus === "suspended") && (
            <div className="space-y-4">
              <AccessDeniedCard
                title={stepStatus === "suspended" ? "Account Suspended" : "Access Not Approved"}
                message={
                  stepStatus === "suspended"
                    ? `Access for ${checkedEmail} is currently suspended. Contact your workspace administrator to restore access.`
                    : `${checkedEmail} is not currently approved for employee access. Public self-registration is disabled; ask your administrator for an activation code.`
                }
              />
              <Button variant="outline" className="w-full" onClick={resetToEmailStep}>
                <ArrowLeft className="h-4 w-4" aria-hidden="true" />
                Try a different email
              </Button>
            </div>
          )}

          {stepStatus === "activated" && (
            <form onSubmit={passwordForm.handleSubmit(handlePasswordLogin)} className="space-y-4" noValidate>
              <div className="space-y-1.5">
                <Label htmlFor="emp-password">Password</Label>
                <div className="relative">
                  <Input
                    id="emp-password"
                    type={showPassword ? "text" : "password"}
                    autoComplete="current-password"
                    placeholder="Enter your password"
                    className="pr-10"
                    {...passwordForm.register("password")}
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
                {passwordForm.formState.errors.password && (
                  <p className="text-xs text-destructive">{passwordForm.formState.errors.password.message}</p>
                )}
              </div>
              <Button type="submit" className="w-full" disabled={passwordForm.formState.isSubmitting}>
                {passwordForm.formState.isSubmitting && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}
                Sign In
              </Button>
              <Button type="button" variant="ghost" className="w-full" onClick={resetToEmailStep}>
                <ArrowLeft className="h-4 w-4" aria-hidden="true" />
                Use another email
              </Button>
            </form>
          )}

          {stepStatus === "pending_activation" && (
            <form onSubmit={activationForm.handleSubmit(handleActivate)} className="space-y-4" noValidate>
              <div className="rounded-lg border border-primary/25 bg-primary/10 p-3 text-xs text-foreground">
                <div className="flex items-start gap-2">
                  <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
                  <span>
                    Your email is approved for onboarding. Enter the one-time activation code provided by your administrator and create your password.
                  </span>
                </div>
              </div>

              <div className="space-y-1.5">
                <Label htmlFor="act-code">One-time activation code</Label>
                <Input
                  id="act-code"
                  type="text"
                  placeholder="WD-XXXX-XXXX"
                  className="font-mono uppercase tracking-wider"
                  {...activationForm.register("activation_code")}
                />
                {activationForm.formState.errors.activation_code && (
                  <p className="text-xs text-destructive">
                    {activationForm.formState.errors.activation_code.message}
                  </p>
                )}
              </div>

              <div className="space-y-1.5">
                <Label htmlFor="act-name">Full name</Label>
                <Input
                  id="act-name"
                  type="text"
                  autoComplete="name"
                  placeholder="Alex Rivera"
                  {...activationForm.register("full_name")}
                />
                {activationForm.formState.errors.full_name && (
                  <p className="text-xs text-destructive">
                    {activationForm.formState.errors.full_name.message}
                  </p>
                )}
              </div>

              <div className="space-y-1.5">
                <Label htmlFor="act-password">New password</Label>
                <div className="relative">
                  <Input
                    id="act-password"
                    type={showPassword ? "text" : "password"}
                    autoComplete="new-password"
                    placeholder="Enter a strong password"
                    aria-describedby="act-password-requirements"
                    className="pr-10"
                    {...activationForm.register("password")}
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
                <p id="act-password-requirements" className="text-xs text-muted-foreground">
                  Note: Password must contain at least one letter and one number, with a minimum length of 10 characters.
                </p>
                {activationForm.formState.errors.password && (
                  <p className="text-xs text-destructive">
                    {activationForm.formState.errors.password.message}
                  </p>
                )}
              </div>

              <div className="space-y-1.5">
                <Label htmlFor="act-confirm">Confirm password</Label>
                <Input
                  id="act-confirm"
                  type={showPassword ? "text" : "password"}
                  autoComplete="new-password"
                  placeholder="Re-enter password"
                  {...activationForm.register("confirm_password")}
                />
                {activationForm.formState.errors.confirm_password && (
                  <p className="text-xs text-destructive">
                    {activationForm.formState.errors.confirm_password.message}
                  </p>
                )}
              </div>

              <Button type="submit" className="w-full" disabled={activationForm.formState.isSubmitting}>
                {activationForm.formState.isSubmitting && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}
                Activate &amp; Enter Dashboard
              </Button>
              <Button type="button" variant="ghost" className="w-full" onClick={resetToEmailStep}>
                <ArrowLeft className="h-4 w-4" aria-hidden="true" />
                Use another email
              </Button>
            </form>
          )}
        </Card>
      </main>
    </div>
  );
}
