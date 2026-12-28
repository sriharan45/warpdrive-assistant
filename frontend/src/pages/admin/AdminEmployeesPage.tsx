import { useState } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Ban, Check, Copy, Loader2, RefreshCw, Search, Trash2, UserPlus, Users } from "lucide-react";
import { useForm } from "react-hook-form";
import { z } from "zod";
import { EmptyState, ErrorBanner } from "@/components/StateFeedback";
import { Badge, Button, Card, Dialog, Input, Label, Skeleton } from "@/components/ui";
import { adminService } from "@/services/adminService";
import { getFriendlyErrorMessage } from "@/services/apiClient";
import type {
  AdminEmployeeApproveResponse,
  DataDeletionCountsOut,
  EmployeeLifecycleStatus,
} from "@/types/api";
import { formatDateTime } from "@/utils/format";

const approveSchema = z.object({
  email: z.string().trim().email("Enter a valid employee email address."),
});

function statusBadgeVariant(status: EmployeeLifecycleStatus) {
  if (status === "active") return "success" as const;
  if (status === "pending_activation") return "warning" as const;
  if (status === "suspended" || status === "locked") return "destructive" as const;
  return "neutral" as const;
}

function formatEmployeeStatusLabel(status: EmployeeLifecycleStatus): string {
  if (status === "active") return "Activated";
  if (status === "pending_activation") return "Pending";
  if (status === "expired") return "Expired";
  if (status === "locked") return "Locked";
  if (status === "suspended") return "Suspended";
  return "Revoked";
}

export function AdminEmployeesPage() {
  const queryClient = useQueryClient();
  const [searchTerm, setSearchTerm] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [actionError, setActionError] = useState<string | null>(null);
  const [issuedApproval, setIssuedApproval] = useState<AdminEmployeeApproveResponse | null>(null);
  const [copiedCode, setCopiedCode] = useState(false);
  const [offboardTarget, setOffboardTarget] = useState<{
    userId: string;
    email: string;
    preview: DataDeletionCountsOut;
  } | null>(null);

  const form = useForm<z.infer<typeof approveSchema>>({
    resolver: zodResolver(approveSchema),
  });

  const employeesQuery = useQuery({
    queryKey: ["admin-employees", statusFilter, searchTerm],
    queryFn: ({ signal }) =>
      adminService.listEmployees(
        { status: statusFilter || undefined, search: searchTerm.trim() || undefined },
        signal,
      ),
  });

  const inviteMutation = useMutation({
    mutationFn: (email: string) => adminService.generateInvitation(email),
    onSuccess: (res) => {
      setActionError(null);
      form.reset();
      setIssuedApproval(res);
      setCopiedCode(false);
      void queryClient.invalidateQueries({ queryKey: ["admin-employees"] });
      void queryClient.invalidateQueries({ queryKey: ["admin-overview"] });
    },
    onError: (err) => setActionError(getFriendlyErrorMessage(err)),
  });

  const regenerateMutation = useMutation({
    mutationFn: (invId: string) => adminService.regenerateEmployeeInvitation(invId),
    onSuccess: (res) => {
      setActionError(null);
      setIssuedApproval(res);
      setCopiedCode(false);
      void queryClient.invalidateQueries({ queryKey: ["admin-employees"] });
      void queryClient.invalidateQueries({ queryKey: ["admin-overview"] });
    },
    onError: (err) => setActionError(getFriendlyErrorMessage(err)),
  });

  const revokeMutation = useMutation({
    mutationFn: (invId: string) => adminService.revokeEmployeeActivation(invId),
    onSuccess: () => {
      setActionError(null);
      void queryClient.invalidateQueries({ queryKey: ["admin-employees"] });
      void queryClient.invalidateQueries({ queryKey: ["admin-overview"] });
    },
    onError: (err) => setActionError(getFriendlyErrorMessage(err)),
  });

  const suspendMutation = useMutation({
    mutationFn: (userId: string) => adminService.suspendEmployee(userId),
    onSuccess: () => {
      setActionError(null);
      void queryClient.invalidateQueries({ queryKey: ["admin-employees"] });
      void queryClient.invalidateQueries({ queryKey: ["admin-overview"] });
    },
    onError: (err) => setActionError(getFriendlyErrorMessage(err)),
  });

  const reactivateMutation = useMutation({
    mutationFn: (userId: string) => adminService.reactivateEmployee(userId),
    onSuccess: () => {
      setActionError(null);
      void queryClient.invalidateQueries({ queryKey: ["admin-employees"] });
      void queryClient.invalidateQueries({ queryKey: ["admin-overview"] });
    },
    onError: (err) => setActionError(getFriendlyErrorMessage(err)),
  });

  const offboardPreviewMutation = useMutation({
    mutationFn: ({ userId }: { userId: string; email: string }) =>
      adminService.offboardEmployee(userId, { dry_run: true }),
    onSuccess: (preview, vars) => {
      setActionError(null);
      setOffboardTarget({ userId: vars.userId, email: vars.email, preview });
    },
    onError: (err) => setActionError(getFriendlyErrorMessage(err)),
  });

  const offboardConfirmMutation = useMutation({
    mutationFn: (userId: string) =>
      adminService.offboardEmployee(userId, {
        dry_run: false,
        delete_neon_project: true,
        anonymize_audit_metadata: true,
      }),
    onSuccess: () => {
      setActionError(null);
      setOffboardTarget(null);
      void queryClient.invalidateQueries({ queryKey: ["admin-employees"] });
      void queryClient.invalidateQueries({ queryKey: ["admin-overview"] });
    },
    onError: (err) => setActionError(getFriendlyErrorMessage(err)),
  });

  const handleCopyCode = async (code: string) => {
    try {
      await navigator.clipboard.writeText(code);
      setCopiedCode(true);
    } catch {
      // Clipboard blocked in headless tests
    }
  };

  const rows = employeesQuery.data?.items ?? [];

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight text-foreground">Employee Invitations &amp; Access</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Enter an employee&apos;s work email to generate a secure one-time activation code to share directly.
        </p>
      </div>

      {/* Generate Invitation Form */}
      <Card className="p-5">
        <h2 className="mb-3 flex items-center gap-2 text-base font-semibold text-foreground">
          <UserPlus className="h-4 w-4 text-primary" aria-hidden="true" />
          Invite Employee
        </h2>

        {actionError && <ErrorBanner title="Action error" message={actionError} className="mb-4" />}

        <form
          onSubmit={form.handleSubmit((vals) => inviteMutation.mutate(vals.email))}
          className="flex flex-col gap-3 sm:flex-row sm:items-end"
          noValidate
        >
          <div className="flex-1 space-y-1.5">
            <Label htmlFor="approve-email">Employee work email</Label>
            <Input
              id="approve-email"
              type="email"
              placeholder="alex.rivera@company.com"
              {...form.register("email")}
            />
            {form.formState.errors.email && (
              <p className="text-xs text-destructive">{form.formState.errors.email.message}</p>
            )}
          </div>
          <Button type="submit" disabled={inviteMutation.isPending}>
            {inviteMutation.isPending ? (
              <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
            ) : (
              <UserPlus className="h-4 w-4" aria-hidden="true" />
            )}
            Generate Invitation
          </Button>
        </form>
      </Card>

      {/* Search and Status Filters */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="relative flex-1 sm:max-w-xs">
          <Search className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
          <Input
            type="search"
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            placeholder="Search by email or name..."
            aria-label="Search employees"
            className="pl-8"
          />
        </div>
        <select
          aria-label="Filter employee status"
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value)}
          className="h-10 rounded-md border border-input bg-background px-3 text-sm"
        >
          <option value="">All statuses</option>
          <option value="active">Activated</option>
          <option value="pending_activation">Pending</option>
          <option value="suspended">Suspended</option>
          <option value="locked">Locked</option>
          <option value="expired">Expired</option>
          <option value="revoked">Revoked</option>
        </select>
      </div>

      {/* Employee Directory Table */}
      {employeesQuery.isLoading ? (
        <Skeleton className="h-56 w-full" />
      ) : employeesQuery.isError ? (
        <ErrorBanner
          message={getFriendlyErrorMessage(employeesQuery.error)}
          onRetry={() => void employeesQuery.refetch()}
        />
      ) : rows.length === 0 ? (
        <EmptyState
          icon={Users}
          title="No employees match filters"
          description="Enter an employee email above and click Generate Invitation to issue a one-time onboarding code."
        />
      ) : (
        <Card className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-border bg-muted/50 text-xs uppercase text-muted-foreground">
              <tr>
                <th className="px-4 py-3">Employee</th>
                <th className="px-4 py-3">Status</th>
                <th className="px-4 py-3">Created</th>
                <th className="px-4 py-3">Last Login / Code Expiry</th>
                <th className="px-4 py-3 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {rows.map((emp) => (
                <tr key={emp.id} className="hover:bg-muted/30">
                  <td className="px-4 py-3">
                    <p className="font-medium text-foreground">{emp.full_name || "Awaiting activation"}</p>
                    <p className="text-xs text-muted-foreground">{emp.email}</p>
                  </td>
                  <td className="px-4 py-3">
                    <Badge variant={statusBadgeVariant(emp.status)}>
                      {formatEmployeeStatusLabel(emp.status)}
                    </Badge>
                  </td>
                  <td className="px-4 py-3 text-xs text-muted-foreground">
                    {formatDateTime(emp.created_at)}
                  </td>
                  <td className="px-4 py-3 text-xs text-muted-foreground">
                    {emp.user_id
                      ? formatDateTime(emp.last_login_at)
                      : `Expires ${formatDateTime(emp.expires_at)}`}
                  </td>
                  <td className="px-4 py-3 text-right">
                    <div className="inline-flex flex-wrap justify-end gap-1.5">
                      {(emp.status === "pending_activation" || emp.status === "expired" || emp.status === "locked") &&
                        emp.invitation_id && (
                          <>
                            <Button
                              size="sm"
                              variant="outline"
                              disabled={regenerateMutation.isPending}
                              onClick={() => regenerateMutation.mutate(emp.invitation_id!)}
                            >
                              <RefreshCw className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
                              Regenerate
                            </Button>
                            <Button
                              size="sm"
                              variant="outline"
                              disabled={revokeMutation.isPending}
                              onClick={() => revokeMutation.mutate(emp.invitation_id!)}
                            >
                              <Ban className="h-3.5 w-3.5 text-destructive" aria-hidden="true" />
                              Revoke
                            </Button>
                          </>
                        )}
                      {emp.status === "active" && emp.user_id && (
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={suspendMutation.isPending}
                          onClick={() => suspendMutation.mutate(emp.user_id!)}
                        >
                          <Ban className="h-3.5 w-3.5 text-destructive" aria-hidden="true" />
                          Suspend
                        </Button>
                      )}
                      {emp.status === "suspended" && emp.user_id && (
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={reactivateMutation.isPending}
                          onClick={() => reactivateMutation.mutate(emp.user_id!)}
                        >
                          <RefreshCw className="h-3.5 w-3.5 text-emerald-600" aria-hidden="true" />
                          Reactivate
                        </Button>
                      )}
                      {(emp.status === "active" || emp.status === "suspended") && emp.user_id && (
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={offboardPreviewMutation.isPending}
                          onClick={() =>
                            offboardPreviewMutation.mutate({ userId: emp.user_id!, email: emp.email })
                          }
                        >
                          <Trash2 className="h-3.5 w-3.5 text-destructive" aria-hidden="true" />
                          Offboard
                        </Button>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}

      {/* Permanent Employee Offboarding Dry-Run Preview Modal */}
      <Dialog
        open={offboardTarget !== null}
        onClose={() => setOffboardTarget(null)}
        title="Confirm Permanent Employee Offboarding"
        description={offboardTarget?.email}
      >
        {offboardTarget && (
          <div className="space-y-4 text-sm">
            <p className="text-muted-foreground">
              Dry-run preview of records to be permanently deleted across the employee&apos;s tenant database and control plane:
            </p>
            <ul className="space-y-1 rounded-lg border border-border bg-muted/30 p-3 text-xs">
              <li>Conversations: {offboardTarget.preview.conversations}</li>
              <li>Messages / Citations / Feedback: {offboardTarget.preview.messages} / {offboardTarget.preview.citations} / {offboardTarget.preview.feedback}</li>
              <li>Permanent / Temporary / Notes: {offboardTarget.preview.permanent_memories} / {offboardTarget.preview.temporary_memories} / {offboardTarget.preview.private_notes}</li>
              <li>Tenant DB Mapping / Neon Project: {offboardTarget.preview.neon_project_id || "None"}</li>
            </ul>
            <div className="flex justify-end gap-2">
              <Button size="sm" variant="outline" onClick={() => setOffboardTarget(null)}>
                Cancel
              </Button>
              <Button
                size="sm"
                variant="destructive"
                disabled={offboardConfirmMutation.isPending}
                onClick={() => offboardConfirmMutation.mutate(offboardTarget.userId)}
              >
                {offboardConfirmMutation.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                Permanently Delete &amp; Offboard
              </Button>
            </div>
          </div>
        )}
      </Dialog>

      {/* One-Time Activation Code Reveal Modal */}
      <Dialog
        open={issuedApproval !== null}
        onClose={() => setIssuedApproval(null)}
        title="One-Time Employee Activation Code"
        description={issuedApproval?.employee.email}
      >
        {issuedApproval && (
          <div className="space-y-4">
            <p className="text-xs text-muted-foreground">{issuedApproval.notice}</p>
            <div className="flex items-center justify-between gap-3 rounded-lg border border-primary/40 bg-primary/10 px-4 py-3">
              <span className="font-mono text-lg font-bold tracking-widest text-foreground">
                {issuedApproval.activation_code}
              </span>
              <Button
                size="sm"
                variant="outline"
                onClick={() => void handleCopyCode(issuedApproval.activation_code)}
              >
                {copiedCode ? (
                  <Check className="h-3.5 w-3.5 text-emerald-600" />
                ) : (
                  <Copy className="h-3.5 w-3.5" />
                )}
                {copiedCode ? "Copied" : "Copy"}
              </Button>
            </div>
            <p className="text-xs text-muted-foreground">
              Expires: {formatDateTime(issuedApproval.expires_at)}
            </p>
          </div>
        )}
      </Dialog>
    </div>
  );
}
