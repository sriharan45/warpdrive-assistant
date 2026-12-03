import { useQuery } from "@tanstack/react-query";
import { BarChart3 } from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { EmptyState, ErrorBanner } from "@/components/StateFeedback";
import { Badge, Card, Skeleton } from "@/components/ui";
import { adminService } from "@/services/adminService";
import { getFriendlyErrorMessage } from "@/services/apiClient";
import { formatLatencyMs } from "@/utils/format";

const CHART_COLORS = ["#4f46e5", "#10b981", "#f59e0b", "#ef4444"];

export function AdminAnalyticsPage() {
  const analyticsQuery = useQuery({
    queryKey: ["admin-analytics"],
    queryFn: ({ signal }) => adminService.getAnalytics(signal),
  });

  if (analyticsQuery.isLoading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-64 w-full" />
        <Skeleton className="h-64 w-full" />
      </div>
    );
  }

  if (analyticsQuery.isError || !analyticsQuery.data) {
    return (
      <ErrorBanner
        message={getFriendlyErrorMessage(analyticsQuery.error)}
        onRetry={() => void analyticsQuery.refetch()}
      />
    );
  }

  const data = analyticsQuery.data;

  const feedbackChartData = [
    { name: "Helpful", value: data.feedback_summary.helpful },
    { name: "Unhelpful", value: data.feedback_summary.unhelpful },
  ].filter((x) => x.value > 0);

  const employeeChartData = [
    { name: "Active", count: data.employee_summary.active },
    { name: "Pending Code", count: data.employee_summary.pending_activation },
    { name: "Suspended", count: data.employee_summary.suspended },
  ];

  const documentChartData = [
    { name: "Indexed", count: data.document_summary.indexed },
    { name: "Failed", count: data.document_summary.failed },
    { name: "Deleted", count: data.document_summary.deleted },
  ];

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight text-foreground">Usage &amp; Quality Analytics</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Metrics computed directly from persisted usage events, feedback submissions, documents, and employee accounts.
        </p>
      </div>

      {/* Row 1: Questions Per Day + Latency */}
      <div className="grid gap-6 lg:grid-cols-2">
        <Card className="p-5">
          <h2 className="mb-4 text-base font-semibold text-foreground">Questions Per Day</h2>
          {data.questions_per_day.length === 0 ? (
            <EmptyState
              icon={BarChart3}
              title="No question history yet"
              description="Questions asked by employees will populate this daily chart."
            />
          ) : (
            <div className="h-64 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={data.questions_per_day}>
                  <CartesianGrid strokeDasharray="3 3" opacity={0.25} />
                  <XAxis dataKey="date" tick={{ fontSize: 12 }} />
                  <YAxis allowDecimals={false} tick={{ fontSize: 12 }} />
                  <Tooltip />
                  <Bar dataKey="questions" name="Questions" fill="#4f46e5" radius={[4, 4, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </Card>

        <Card className="p-5">
          <h2 className="mb-4 text-base font-semibold text-foreground">Average Answer Latency (ms)</h2>
          {data.questions_per_day.length === 0 ? (
            <EmptyState
              icon={BarChart3}
              title="No latency measurements yet"
              description="Response latency telemetry appears automatically once queries execute."
            />
          ) : (
            <div className="h-64 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={data.questions_per_day}>
                  <CartesianGrid strokeDasharray="3 3" opacity={0.25} />
                  <XAxis dataKey="date" tick={{ fontSize: 12 }} />
                  <YAxis tick={{ fontSize: 12 }} />
                  <Tooltip />
                  <Bar dataKey="avg_latency_ms" name="Avg Latency (ms)" fill="#7c3aed" radius={[4, 4, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </Card>
      </div>

      {/* Row 2: Feedback Split + Employee Status + Document Status */}
      <div className="grid gap-6 lg:grid-cols-3">
        <Card className="p-5">
          <h2 className="mb-4 text-base font-semibold text-foreground">Helpful vs. Unhelpful Feedback</h2>
          {feedbackChartData.length === 0 ? (
            <EmptyState
              title="No feedback recorded"
              description="Feedback counts will render here once submitted."
            />
          ) : (
            <div className="h-56 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <PieChart>
                  <Pie
                    data={feedbackChartData}
                    dataKey="value"
                    nameKey="name"
                    cx="50%"
                    cy="50%"
                    innerRadius={45}
                    outerRadius={75}
                    paddingAngle={4}
                  >
                    {feedbackChartData.map((entry, idx) => (
                      <Cell key={entry.name} fill={idx === 0 ? "#10b981" : "#ef4444"} />
                    ))}
                  </Pie>
                  <Tooltip />
                </PieChart>
              </ResponsiveContainer>
            </div>
          )}
        </Card>

        <Card className="p-5">
          <h2 className="mb-4 text-base font-semibold text-foreground">Employee Accounts</h2>
          <div className="h-56 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={employeeChartData}>
                <CartesianGrid strokeDasharray="3 3" opacity={0.25} />
                <XAxis dataKey="name" tick={{ fontSize: 12 }} />
                <YAxis allowDecimals={false} tick={{ fontSize: 12 }} />
                <Tooltip />
                <Bar dataKey="count" name="Employees">
                  {employeeChartData.map((entry, idx) => (
                    <Cell key={entry.name} fill={CHART_COLORS[idx % CHART_COLORS.length]} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        </Card>

        <Card className="p-5">
          <h2 className="mb-4 text-base font-semibold text-foreground">Document Counts</h2>
          <div className="h-56 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={documentChartData}>
                <CartesianGrid strokeDasharray="3 3" opacity={0.25} />
                <XAxis dataKey="name" tick={{ fontSize: 12 }} />
                <YAxis allowDecimals={false} tick={{ fontSize: 12 }} />
                <Tooltip />
                <Bar dataKey="count" name="Documents" fill="#4f46e5" radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </Card>
      </div>

      {/* Row 3: Provider Breakdown Table */}
      <Card className="p-5">
        <h2 className="mb-4 text-base font-semibold text-foreground">Provider Usage Breakdown</h2>
        {data.provider_usage.length === 0 ? (
          <EmptyState
            title="No provider telemetry recorded"
            description="Provider usage statistics populate as chat answers run."
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-border bg-muted/50 text-xs uppercase text-muted-foreground">
                <tr>
                  <th className="px-4 py-2.5">Provider / Model</th>
                  <th className="px-4 py-2.5">Requests</th>
                  <th className="px-4 py-2.5">Success / No-Evidence / Errors</th>
                  <th className="px-4 py-2.5">Input / Output Tokens</th>
                  <th className="px-4 py-2.5">Avg Latency</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {data.provider_usage.map((p) => (
                  <tr key={`${p.provider}-${p.model_name}`}>
                    <td className="px-4 py-3 font-medium">
                      <Badge variant="default" className="mr-2">
                        {p.provider}
                      </Badge>
                      <span className="font-mono text-xs">{p.model_name}</span>
                    </td>
                    <td className="px-4 py-3 font-mono text-xs">{p.requests}</td>
                    <td className="px-4 py-3 text-xs">
                      {p.success_count} ok / {p.no_evidence_count} guard / {p.error_count} err
                    </td>
                    <td className="px-4 py-3 font-mono text-xs">
                      {p.total_input_tokens} in / {p.total_output_tokens} out
                    </td>
                    <td className="px-4 py-3 text-xs">{formatLatencyMs(p.avg_latency_ms)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
