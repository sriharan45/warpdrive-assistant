import { useQuery } from "@tanstack/react-query";
import { useAuth } from "@/app/AuthContext";
import { ErrorBanner } from "@/components/StateFeedback";
import { ThemeToggle } from "@/components/ThemeToggle";
import { Badge, Card, Skeleton } from "@/components/ui";
import { adminService } from "@/services/adminService";
import { getFriendlyErrorMessage } from "@/services/apiClient";
import { formatBytes } from "@/utils/format";

export function AdminSettingsPage() {
  const { user } = useAuth();
  const settingsQuery = useQuery({
    queryKey: ["admin-safe-settings"],
    queryFn: ({ signal }) => adminService.getSettings(signal),
  });

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight text-foreground">Workspace Settings</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Appearance preferences, administrator profile, and sanitized runtime configuration (secrets remain strictly server-side).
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
    </div>
  );
}
