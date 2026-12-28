import { useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { KeyRound, Loader2, ShieldCheck } from "lucide-react";
import { useAuth } from "@/app/AuthContext";
import { ErrorBanner } from "@/components/StateFeedback";
import { ThemeToggle } from "@/components/ThemeToggle";
import { Badge, Button, Card, Dialog, Input, Label, Skeleton } from "@/components/ui";
import { adminService } from "@/services/adminService";
import { getFriendlyErrorMessage } from "@/services/apiClient";
import { authService } from "@/services/authService";
import type { MfaSetupResponse } from "@/types/api";
import { formatBytes } from "@/utils/format";

export function AdminSettingsPage() {
  const { user, setAuthenticatedUser } = useAuth();
  const queryClient = useQueryClient();
  const [mfaError, setMfaError] = useState<string | null>(null);
  const [setupPayload, setSetupPayload] = useState<MfaSetupResponse | null>(null);
  const [confirmPassword, setConfirmPassword] = useState("");
  const [confirmCode, setConfirmCode] = useState("");
  const [revealedRecoveryCodes, setRevealedRecoveryCodes] = useState<string[] | null>(null);
  const [actionMode, setActionMode] = useState<"disable" | "regenerate" | null>(null);
  const [actionPassword, setActionPassword] = useState("");
  const [actionCode, setActionCode] = useState("");

  const settingsQuery = useQuery({
    queryKey: ["admin-safe-settings"],
    queryFn: ({ signal }) => adminService.getSettings(signal),
  });

  const mfaStatusQuery = useQuery({
    queryKey: ["admin-mfa-status"],
    queryFn: ({ signal }) => authService.getAdminMfaStatus(signal),
  });

  const setupMutation = useMutation({
    mutationFn: () => authService.setupAdminMfa(),
    onSuccess: (res) => {
      setMfaError(null);
      setSetupPayload(res);
      setConfirmPassword("");
      setConfirmCode("");
    },
    onError: (err) => setMfaError(getFriendlyErrorMessage(err)),
  });

  const confirmMutation = useMutation({
    mutationFn: ({ currentPassword, code }: { currentPassword: string; code: string }) =>
      authService.confirmAdminMfa(currentPassword, code),
    onSuccess: (res) => {
      setMfaError(null);
      setSetupPayload(null);
      setConfirmPassword("");
      setConfirmCode("");
      setRevealedRecoveryCodes(res.recovery_codes);
      setAuthenticatedUser(res.user);
      void queryClient.invalidateQueries({ queryKey: ["admin-mfa-status"] });
    },
    onError: (err) => setMfaError(getFriendlyErrorMessage(err)),
  });

  const securityActionMutation = useMutation({
    mutationFn: async ({
      mode,
      currentPassword,
      code,
    }: {
      mode: "disable" | "regenerate";
      currentPassword: string;
      code: string;
    }) => {
      if (mode === "disable") {
        const res = await authService.disableAdminMfa(currentPassword, code);
        return { user: res.user, recoveryCodes: null as string[] | null };
      }
      const res = await authService.regenerateAdminRecoveryCodes(currentPassword, code);
      return { user: res.user, recoveryCodes: res.recovery_codes };
    },
    onSuccess: (res) => {
      setMfaError(null);
      setActionMode(null);
      setActionPassword("");
      setActionCode("");
      if (res.recoveryCodes) {
        setRevealedRecoveryCodes(res.recoveryCodes);
      }
      setAuthenticatedUser(res.user);
      void queryClient.invalidateQueries({ queryKey: ["admin-mfa-status"] });
    },
    onError: (err) => setMfaError(getFriendlyErrorMessage(err)),
  });

  const handleConfirmSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (!confirmPassword || !confirmCode.trim()) return;
    confirmMutation.mutate({ currentPassword: confirmPassword, code: confirmCode.trim() });
  };

  const handleSecurityActionSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (!actionMode || !actionPassword || !actionCode.trim()) return;
    securityActionMutation.mutate({
      mode: actionMode,
      currentPassword: actionPassword,
      code: actionCode.trim(),
    });
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight text-foreground">Workspace Settings</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Appearance preferences, administrator MFA security, and sanitized runtime configuration (secrets remain strictly server-side).
        </p>
      </div>

      <div className="grid gap-6 lg:grid-cols-2">
        <Card className="space-y-4 p-5">
          <h2 className="text-base font-semibold text-foreground">Appearance &amp; Theme</h2>
          <p className="text-sm text-muted-foreground">
            Switch between Midnight Light and Midnight Dark mode. Saved locally in browser preferences.
          </p>
          <ThemeToggle showLabel />
        </Card>

        <Card className="space-y-2 p-5">
          <h2 className="text-base font-semibold text-foreground">Administrator Profile</h2>
          <dl className="space-y-1.5 text-sm">
            <div className="flex justify-between">
              <dt className="text-muted-foreground">Name</dt>
              <dd className="font-medium text-foreground">{user?.full_name}</dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-muted-foreground">Email</dt>
              <dd className="font-medium text-foreground">{user?.email}</dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-muted-foreground">Role</dt>
              <dd>
                <Badge variant="default">{user?.role}</Badge>
              </dd>
            </div>
          </dl>
        </Card>
      </div>

      <Card className="space-y-4 p-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <ShieldCheck className="h-4 w-4 text-primary" aria-hidden="true" />
            <h2 className="text-base font-semibold text-foreground">
              Administrator Multi-Factor Authentication (TOTP)
            </h2>
          </div>
          {mfaStatusQuery.data && (
            <Badge variant={mfaStatusQuery.data.mfa_enabled ? "success" : "warning"}>
              {mfaStatusQuery.data.mfa_enabled ? "MFA Enabled" : "Not Enrolled"}
            </Badge>
          )}
        </div>

        <p className="text-sm text-muted-foreground">
          Protect administrator access using an authenticator app (TOTP) and single-use recovery codes. Changes immediately revoke older active sessions.
        </p>

        {mfaError && <ErrorBanner message={mfaError} className="mt-2" />}

        {mfaStatusQuery.isLoading ? (
          <Skeleton className="h-16 w-full" />
        ) : mfaStatusQuery.isError || !mfaStatusQuery.data ? (
          <ErrorBanner
            message={getFriendlyErrorMessage(mfaStatusQuery.error)}
            onRetry={() => void mfaStatusQuery.refetch()}
          />
        ) : mfaStatusQuery.data.mfa_enabled ? (
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border bg-muted/30 p-3 text-sm">
            <div>
              <p className="font-medium text-foreground">Authenticator app active</p>
              <p className="text-xs text-muted-foreground">
                Remaining unused recovery codes: {mfaStatusQuery.data.recovery_codes_remaining}
              </p>
            </div>
            <div className="flex flex-wrap gap-2">
              <Button
                size="sm"
                variant="outline"
                onClick={() => {
                  setMfaError(null);
                  setActionMode("regenerate");
                }}
              >
                <KeyRound className="h-3.5 w-3.5" aria-hidden="true" />
                Regenerate Recovery Codes
              </Button>
              <Button
                size="sm"
                variant="outline"
                onClick={() => {
                  setMfaError(null);
                  setActionMode("disable");
                }}
              >
                Disable MFA
              </Button>
            </div>
          </div>
        ) : setupPayload ? (
          <form onSubmit={handleConfirmSubmit} className="space-y-4 rounded-lg border border-border p-4">
            <div className="space-y-1 text-xs">
              <p className="font-medium text-foreground">Manual Authenticator Setup Key</p>
              <p className="rounded bg-muted px-2.5 py-1.5 font-mono text-sm tracking-wider text-foreground">
                {setupPayload.secret}
              </p>
              <p className="break-all text-muted-foreground">URI: {setupPayload.otpauth_uri}</p>
            </div>
            <div className="grid gap-3 sm:grid-cols-2">
              <div className="space-y-1">
                <Label htmlFor="mfa-confirm-password">Current Password</Label>
                <Input
                  id="mfa-confirm-password"
                  type="password"
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  required
                />
              </div>
              <div className="space-y-1">
                <Label htmlFor="mfa-confirm-code">6-Digit Authenticator Code</Label>
                <Input
                  id="mfa-confirm-code"
                  type="text"
                  placeholder="123456"
                  value={confirmCode}
                  onChange={(e) => setConfirmCode(e.target.value)}
                  required
                />
              </div>
            </div>
            <div className="flex gap-2">
              <Button type="submit" size="sm" disabled={confirmMutation.isPending}>
                {confirmMutation.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                Verify &amp; Enable MFA
              </Button>
              <Button type="button" size="sm" variant="outline" onClick={() => setSetupPayload(null)}>
                Cancel
              </Button>
            </div>
          </form>
        ) : (
          <div>
            <Button size="sm" onClick={() => setupMutation.mutate()} disabled={setupMutation.isPending}>
              {setupMutation.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              Enroll Authenticator MFA
            </Button>
          </div>
        )}
      </Card>

      <Card className="p-5">
        <h2 className="mb-4 text-base font-semibold text-foreground">Backend Model &amp; RAG Configuration</h2>
        {settingsQuery.isLoading ? (
          <Skeleton className="h-40 w-full" />
        ) : settingsQuery.isError || !settingsQuery.data ? (
          <ErrorBanner
            message={getFriendlyErrorMessage(settingsQuery.error)}
            onRetry={() => void settingsQuery.refetch()}
          />
        ) : (
          <dl className="grid gap-4 text-sm sm:grid-cols-2 lg:grid-cols-3">
            <div>
              <dt className="text-xs text-muted-foreground">Configured LLM Provider</dt>
              <dd className="mt-1 font-medium text-foreground">
                {settingsQuery.data.llm_provider} ({settingsQuery.data.gemini_model})
              </dd>
            </div>
            <div>
              <dt className="text-xs text-muted-foreground">LLM Readiness / Gemini Key</dt>
              <dd className="mt-1 flex gap-2">
                <Badge variant={settingsQuery.data.llm_ready ? "success" : "warning"}>
                  {settingsQuery.data.llm_ready ? "Ready" : "Unavailable"}
                </Badge>
                <Badge variant={settingsQuery.data.gemini_configured ? "success" : "neutral"}>
                  Key {settingsQuery.data.gemini_configured ? "Configured" : "Not Set"}
                </Badge>
              </dd>
            </div>
            <div>
              <dt className="text-xs text-muted-foreground">Embedding Engine</dt>
              <dd className="mt-1 font-medium text-foreground">
                {settingsQuery.data.embedding_provider} / {settingsQuery.data.embedding_model} ({settingsQuery.data.embedding_dimension}d)
              </dd>
            </div>
            <div>
              <dt className="text-xs text-muted-foreground">Storage Provider</dt>
              <dd className="mt-1 font-medium text-foreground">
                {settingsQuery.data.document_storage_provider} (Max {formatBytes(settingsQuery.data.max_upload_file_bytes)})
              </dd>
            </div>
            <div>
              <dt className="text-xs text-muted-foreground">Chunking &amp; Retrieval</dt>
              <dd className="mt-1 font-medium text-foreground">
                {settingsQuery.data.chunk_size} chars / {settingsQuery.data.chunk_overlap} overlap • Top-{settingsQuery.data.rag_top_k} (min sim {settingsQuery.data.rag_min_similarity})
              </dd>
            </div>
            <div>
              <dt className="text-xs text-muted-foreground">Chat Guardrails &amp; Rate Limit</dt>
              <dd className="mt-1 font-medium text-foreground">
                {settingsQuery.data.chat_rate_limit_max_requests} req / {settingsQuery.data.chat_rate_limit_window_seconds}s • Max {settingsQuery.data.max_output_tokens} out tokens
              </dd>
            </div>
          </dl>
        )}
      </Card>

      <Dialog
        open={revealedRecoveryCodes !== null}
        onClose={() => setRevealedRecoveryCodes(null)}
        title="Save Single-Use MFA Recovery Codes"
        description="Store these backup codes in a secure password manager. Each code works only once and cannot be viewed again."
      >
        {revealedRecoveryCodes && (
          <div className="space-y-3">
            <div className="grid grid-cols-2 gap-2 rounded-lg border border-border bg-muted/40 p-3 font-mono text-sm">
              {revealedRecoveryCodes.map((code) => (
                <span key={code}>{code}</span>
              ))}
            </div>
            <Button size="sm" onClick={() => setRevealedRecoveryCodes(null)}>
              I Have Saved These Codes
            </Button>
          </div>
        )}
      </Dialog>

      <Dialog
        open={actionMode !== null}
        onClose={() => setActionMode(null)}
        title={actionMode === "disable" ? "Disable Administrator MFA" : "Regenerate MFA Recovery Codes"}
        description="Enter both your current password and a valid authenticator or recovery code."
      >
        <form onSubmit={handleSecurityActionSubmit} className="space-y-3">
          <div className="space-y-1">
            <Label htmlFor="mfa-action-password">Current Password</Label>
            <Input
              id="mfa-action-password"
              type="password"
              value={actionPassword}
              onChange={(e) => setActionPassword(e.target.value)}
              required
            />
          </div>
          <div className="space-y-1">
            <Label htmlFor="mfa-action-code">Authenticator or Recovery Code</Label>
            <Input
              id="mfa-action-code"
              type="text"
              value={actionCode}
              onChange={(e) => setActionCode(e.target.value)}
              required
            />
          </div>
          <div className="flex justify-end gap-2">
            <Button type="button" size="sm" variant="outline" onClick={() => setActionMode(null)}>
              Cancel
            </Button>
            <Button type="submit" size="sm" disabled={securityActionMutation.isPending}>
              {securityActionMutation.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              Confirm
            </Button>
          </div>
        </form>
      </Dialog>
    </div>
  );
}
