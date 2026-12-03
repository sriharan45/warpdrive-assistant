import { useQuery } from "@tanstack/react-query";
import { Activity, FileText, MessageSquare, ThumbsUp, Users } from "lucide-react";
import { EmptyState, ErrorBanner } from "@/components/StateFeedback";
import { Badge, Card, Skeleton } from "@/components/ui";
import { adminService } from "@/services/adminService";
import { getFriendlyErrorMessage } from "@/services/apiClient";
import { formatDateTime } from "@/utils/format";

export function AdminOverviewPage() {
  const overviewQuery = useQuery({
    queryKey: ["admin-overview"],
    queryFn: ({ signal }) => adminService.getOverview(signal),
  });

  if (overviewQuery.isLoading) {
    return (
      <div className="space-y-6">
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {[1, 2, 3, 4].map((i) => (
            <Skeleton key={i} className="h-28 w-full" />
          ))}
        </div>
        <Skeleton className="h-64 w-full" />
      </div>
    );
  }

  if (overviewQuery.isError || !overviewQuery.data) {
    return (
      <ErrorBanner
        message={getFriendlyErrorMessage(overviewQuery.error, "Unable to load overview metrics.")}
        onRetry={() => void overviewQuery.refetch()}
      />
    );
  }

  const d = overviewQuery.data;
  const kpis = [
    {
      label: "Employees",
      value: d.total_employees,
      sub: `${d.active_employees} active • ${d.pending_activation_employees} pending`,
      icon: Users,
    },
    {
      label: "Documents",
      value: d.total_documents,
      sub: `${d.indexed_documents} indexed • ${d.failed_documents} failed`,
      icon: FileText,
    },
    {
      label: "Total Questions",
      value: d.total_questions,
      sub: "Recorded user queries",
      icon: MessageSquare,
    },
    {
      label: "Answer Feedback",
      value: d.helpful_feedback_count + d.unhelpful_feedback_count,
      sub: `${d.helpful_feedback_count} helpful • ${d.unhelpful_feedback_count} unhelpful`,
      icon: ThumbsUp,
    },
  ];

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight text-foreground">Workspace Overview</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Live operational snapshot derived strictly from recorded PostgreSQL/SQLite state.
        </p>
      </div>

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {kpis.map(({ label, value, sub, icon: Icon }) => (
          <Card key={label} className="p-5">
            <div className="flex items-center justify-between text-muted-foreground">
              <span className="text-xs font-medium uppercase tracking-wider">{label}</span>
              <Icon className="h-4 w-4 text-primary" aria-hidden="true" />
            </div>
            <p className="mt-2 text-3xl font-bold text-foreground">{value}</p>
            <p className="mt-1 text-xs text-muted-foreground">{sub}</p>
          </Card>
        ))}
      </div>

      <Card className="p-5">
        <div className="mb-4 flex items-center gap-2">
          <Activity className="h-4 w-4 text-primary" aria-hidden="true" />
          <h2 className="text-base font-semibold text-foreground">Recent Activity</h2>
        </div>

        {d.recent_activity.length === 0 ? (
          <EmptyState
            title="No audit events yet"
            description="Employee activations, document uploads, and conversation deletions will appear here."
          />
        ) : (
          <div className="divide-y divide-border">
            {d.recent_activity.map((ev) => (
              <div
                key={ev.id}
                className="flex flex-col gap-1 py-3 text-sm sm:flex-row sm:items-center sm:justify-between"
              >
                <div className="flex flex-wrap items-center gap-2">
                  <Badge variant="default" className="font-mono text-[11px]">
                    {ev.action}
                  </Badge>
                  <span className="text-foreground">
                    {ev.actor_email || "System"}
                  </span>
                  {ev.target_id && (
                    <span className="font-mono text-xs text-muted-foreground">
                      {ev.target_id.slice(0, 24)}
                    </span>
                  )}
                </div>
                <span className="text-xs text-muted-foreground">
                  {formatDateTime(ev.created_at)}
                </span>
              </div>
            ))}
          </div>
        )}
      </Card>
    </div>
  );
}
