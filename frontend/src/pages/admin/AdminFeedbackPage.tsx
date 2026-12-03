import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ThumbsUp } from "lucide-react";
import { EmptyState, ErrorBanner } from "@/components/StateFeedback";
import { Badge, Card, Input, Label, Skeleton } from "@/components/ui";
import { adminService } from "@/services/adminService";
import { getFriendlyErrorMessage } from "@/services/apiClient";
import { formatDateTime } from "@/utils/format";

export function AdminFeedbackPage() {
  const [rating, setRating] = useState("");
  const [employeeId, setEmployeeId] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");

  const employeesQuery = useQuery({
    queryKey: ["admin-employees-feedback-filter"],
    queryFn: ({ signal }) => adminService.listEmployees({ limit: 500 }, signal),
  });

  const feedbackQuery = useQuery({
    queryKey: ["admin-feedback", rating, employeeId, dateFrom, dateTo],
    queryFn: ({ signal }) =>
      adminService.listFeedback(
        {
          rating: rating || undefined,
          employee_id: employeeId || undefined,
          date_from: dateFrom ? new Date(`${dateFrom}T00:00:00Z`).toISOString() : undefined,
          date_to: dateTo ? new Date(`${dateTo}T23:59:59Z`).toISOString() : undefined,
        },
        signal,
      ),
  });

  const employeesWithIds = (employeesQuery.data?.items ?? []).filter((e) => e.user_id !== null);
  const items = feedbackQuery.data?.items ?? [];

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight text-foreground">Answer Quality Feedback</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Review employee ratings, written reasons, assistant excerpts, and active provider attribution.
        </p>
      </div>

      <Card className="grid gap-3 p-4 sm:grid-cols-2 lg:grid-cols-4">
        <div className="space-y-1">
          <Label htmlFor="fb-rating">Rating</Label>
          <select
            id="fb-rating"
            value={rating}
            onChange={(e) => setRating(e.target.value)}
            className="h-10 w-full rounded-md border border-input bg-background px-3 text-sm"
          >
            <option value="">All ratings</option>
            <option value="helpful">Helpful</option>
            <option value="unhelpful">Unhelpful</option>
          </select>
        </div>

        <div className="space-y-1">
          <Label htmlFor="fb-emp">Employee</Label>
          <select
            id="fb-emp"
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
          <Label htmlFor="fb-from">From date</Label>
          <Input id="fb-from" type="date" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} />
        </div>

        <div className="space-y-1">
          <Label htmlFor="fb-to">To date</Label>
          <Input id="fb-to" type="date" value={dateTo} onChange={(e) => setDateTo(e.target.value)} />
        </div>
      </Card>

      {feedbackQuery.isLoading ? (
        <Skeleton className="h-56 w-full" />
      ) : feedbackQuery.isError ? (
        <ErrorBanner
          message={getFriendlyErrorMessage(feedbackQuery.error)}
          onRetry={() => void feedbackQuery.refetch()}
        />
      ) : items.length === 0 ? (
        <EmptyState
          icon={ThumbsUp}
          title="No feedback submissions yet"
          description="Employee ratings on assistant answers will appear here for review."
        />
      ) : (
        <div className="space-y-3">
          {items.map((item) => (
            <Card key={item.id} className="p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge variant={item.rating === "helpful" ? "success" : "destructive"}>
                    {item.rating}
                  </Badge>
                  <span className="text-xs font-medium text-foreground">{item.employee_email}</span>
                  {item.model_name && (
                    <Badge variant="neutral">
                      {item.provider}/{item.model_name}
                    </Badge>
                  )}
                </div>
                <span className="text-xs text-muted-foreground">{formatDateTime(item.created_at)}</span>
              </div>
              {item.reason && (
                <p className="mt-2 rounded-md bg-muted/50 px-3 py-2 text-sm text-foreground">
                  Reason: {item.reason}
                </p>
              )}
              <p className="mt-2 text-xs text-muted-foreground">
                Assistant response excerpt: {item.assistant_excerpt}
              </p>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}
