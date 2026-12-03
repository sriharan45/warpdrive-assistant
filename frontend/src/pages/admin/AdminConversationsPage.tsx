import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { BookOpen, Eye, MessageSquare, Search } from "lucide-react";
import { EmptyState, ErrorBanner } from "@/components/StateFeedback";
import { Badge, Button, Card, Dialog, Input, Label, Skeleton } from "@/components/ui";
import { adminService } from "@/services/adminService";
import { getFriendlyErrorMessage } from "@/services/apiClient";
import { formatDateTime, formatLatencyMs } from "@/utils/format";

export function AdminConversationsPage() {
  const [search, setSearch] = useState("");
  const [employeeId, setEmployeeId] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [includeDeleted, setIncludeDeleted] = useState(true);
  const [selectedConvId, setSelectedConvId] = useState<string | null>(null);

  const employeesQuery = useQuery({
    queryKey: ["admin-employees-filter"],
    queryFn: ({ signal }) => adminService.listEmployees({ limit: 500 }, signal),
  });

  const convsQuery = useQuery({
    queryKey: ["admin-conversations", search, employeeId, dateFrom, dateTo, includeDeleted],
    queryFn: ({ signal }) =>
      adminService.listConversations(
        {
          search: search.trim() || undefined,
          employee_id: employeeId || undefined,
          date_from: dateFrom ? new Date(`${dateFrom}T00:00:00Z`).toISOString() : undefined,
          date_to: dateTo ? new Date(`${dateTo}T23:59:59Z`).toISOString() : undefined,
          include_deleted: includeDeleted,
        },
        signal,
      ),
  });

  const detailQuery = useQuery({
    queryKey: ["admin-conversation-detail", selectedConvId],
    queryFn: ({ signal }) => adminService.getConversationDetail(selectedConvId!, signal),
    enabled: selectedConvId !== null,
  });

  const employeesWithIds = (employeesQuery.data?.items ?? []).filter((e) => e.user_id !== null);
  const items = convsQuery.data?.items ?? [];

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight text-foreground">Conversation Audit Log</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Inspect employee questions, grounded answers, citations, and retained soft-deleted conversations.
        </p>
      </div>

      {/* Filters */}
      <Card className="grid gap-3 p-4 sm:grid-cols-2 lg:grid-cols-5">
        <div className="space-y-1">
          <Label htmlFor="adm-conv-search">Search text</Label>
          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
            <Input
              id="adm-conv-search"
              type="search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Title or message..."
              className="pl-8"
            />
          </div>
        </div>

        <div className="space-y-1">
          <Label htmlFor="adm-conv-emp">Employee</Label>
          <select
            id="adm-conv-emp"
            value={employeeId}
            onChange={(e) => setEmployeeId(e.target.value)}
            className="h-10 w-full rounded-md border border-input bg-background px-3 text-sm"
          >
            <option value="">All employees</option>
            {employeesWithIds.map((emp) => (
              <option key={emp.user_id!} value={emp.user_id!}>
                {emp.full_name || emp.email}
              </option>
            ))}
          </select>
        </div>

        <div className="space-y-1">
          <Label htmlFor="adm-conv-from">From date</Label>
          <Input
            id="adm-conv-from"
            type="date"
            value={dateFrom}
            onChange={(e) => setDateFrom(e.target.value)}
          />
        </div>

        <div className="space-y-1">
          <Label htmlFor="adm-conv-to">To date</Label>
          <Input
            id="adm-conv-to"
            type="date"
            value={dateTo}
            onChange={(e) => setDateTo(e.target.value)}
          />
        </div>

        <div className="flex items-end pb-2">
          <label className="flex items-center gap-2 text-xs text-muted-foreground">
            <input
              type="checkbox"
              checked={includeDeleted}
              onChange={(e) => setIncludeDeleted(e.target.checked)}
              className="rounded border-input"
            />
            Include employee-deleted threads
          </label>
        </div>
      </Card>

      {convsQuery.isLoading ? (
        <Skeleton className="h-56 w-full" />
      ) : convsQuery.isError ? (
        <ErrorBanner
          message={getFriendlyErrorMessage(convsQuery.error)}
          onRetry={() => void convsQuery.refetch()}
        />
      ) : items.length === 0 ? (
        <EmptyState
          icon={MessageSquare}
          title="No conversations found"
          description="Try broadening filters or wait until employees submit chat questions."
        />
      ) : (
        <Card className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-border bg-muted/50 text-xs uppercase text-muted-foreground">
              <tr>
                <th className="px-4 py-3">Conversation</th>
                <th className="px-4 py-3">Employee</th>
                <th className="px-4 py-3">Messages</th>
                <th className="px-4 py-3">Retention</th>
                <th className="px-4 py-3">Updated</th>
                <th className="px-4 py-3 text-right">Inspect</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {items.map((c) => (
                <tr key={c.id} className="hover:bg-muted/30">
                  <td className="px-4 py-3 font-medium text-foreground">{c.title}</td>
                  <td className="px-4 py-3 text-xs">
                    <p className="text-foreground">{c.employee_name}</p>
                    <p className="text-muted-foreground">{c.employee_email}</p>
                  </td>
                  <td className="px-4 py-3 font-mono text-xs">{c.message_count}</td>
                  <td className="px-4 py-3">
                    {c.deleted_at ? (
                      <Badge variant="warning">Deleted (Admin Retained)</Badge>
                    ) : (
                      <Badge variant="success">Active</Badge>
                    )}
                  </td>
                  <td className="px-4 py-3 text-xs text-muted-foreground">
                    {formatDateTime(c.updated_at)}
                  </td>
                  <td className="px-4 py-3 text-right">
                    <Button size="sm" variant="outline" onClick={() => setSelectedConvId(c.id)}>
                      <Eye className="h-3.5 w-3.5" />
                      View
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}

      {/* Full Conversation Detail Modal */}
      <Dialog
        open={selectedConvId !== null}
        onClose={() => setSelectedConvId(null)}
        title={detailQuery.data?.title || "Conversation Transcript"}
        description={
          detailQuery.data
            ? `${detailQuery.data.employee_name} (${detailQuery.data.employee_email})${
                detailQuery.data.deleted_at ? ` • Soft-deleted ${formatDateTime(detailQuery.data.deleted_at)}` : ""
              }`
            : undefined
        }
      >
        {detailQuery.isLoading ? (
          <Skeleton className="h-48 w-full" />
        ) : detailQuery.isError ? (
          <ErrorBanner message={getFriendlyErrorMessage(detailQuery.error)} />
        ) : detailQuery.data ? (
          <div className="max-h-[65vh] space-y-3 overflow-y-auto pr-1">
            {detailQuery.data.messages.map((m) => (
              <div
                key={m.id}
                className="rounded-lg border border-border bg-muted/30 p-3 text-xs space-y-2"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <Badge variant={m.role === "user" ? "default" : "neutral"}>{m.role}</Badge>
                  <div className="flex items-center gap-2 text-muted-foreground">
                    {m.model_name && (
                      <span>
                        {m.provider}/{m.model_name}
                      </span>
                    )}
                    {m.latency_ms !== null && <span>{formatLatencyMs(m.latency_ms)}</span>}
                    <span>{formatDateTime(m.created_at)}</span>
                  </div>
                </div>
                <p className="whitespace-pre-wrap text-sm text-foreground">{m.content}</p>
                {m.citations.length > 0 && (
                  <div className="space-y-1 border-t border-border pt-2">
                    <p className="flex items-center gap-1 font-semibold text-muted-foreground">
                      <BookOpen className="h-3 w-3" /> Citations ({m.citations.length})
                    </p>
                    {m.citations.map((cit) => (
                      <div key={cit.id} className="rounded bg-card p-2 border border-border">
                        <span className="font-medium text-foreground">{cit.document_title}</span> (
                        {cit.original_filename}
                        {cit.page_number ? `, p.${cit.page_number}` : ""}) —{" "}
                        <span className="font-mono">{(cit.source_relevance_score * 100).toFixed(1)}%</span>
                        <p className="mt-1 text-muted-foreground">{cit.supporting_excerpt}</p>
                      </div>
                    ))}
                  </div>
                )}
                {m.feedback && (
                  <div className="flex items-center gap-2 border-t border-border pt-2">
                    <Badge variant={m.feedback.rating === "helpful" ? "success" : "destructive"}>
                      {m.feedback.rating}
                    </Badge>
                    {m.feedback.reason && <span className="text-muted-foreground">{m.feedback.reason}</span>}
                  </div>
                )}
              </div>
            ))}
          </div>
        ) : null}
      </Dialog>
    </div>
  );
}
