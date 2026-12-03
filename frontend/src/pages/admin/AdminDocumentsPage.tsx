import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Eye, FileText, Loader2, RefreshCw, Search, Trash2, Upload } from "lucide-react";
import { EmptyState, ErrorBanner } from "@/components/StateFeedback";
import { Badge, Button, Card, Dialog, Input, Label, Skeleton } from "@/components/ui";
import { adminService } from "@/services/adminService";
import { ApiError, getFriendlyErrorMessage } from "@/services/apiClient";
import type { DocumentSummary } from "@/types/api";
import { formatBytes, formatDateTime } from "@/utils/format";

const MAX_UPLOAD_BYTES = 15 * 1024 * 1024;
const ALLOWED_EXTS = new Set(["pdf", "docx", "txt"]);

function statusVariant(status: DocumentSummary["status"]) {
  if (status === "indexed") return "success" as const;
  if (status === "failed") return "destructive" as const;
  if (status === "processing" || status === "uploaded") return "warning" as const;
  return "neutral" as const;
}

export function AdminDocumentsPage() {
  const queryClient = useQueryClient();

  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [titleInput, setTitleInput] = useState("");
  const [replaceExisting, setReplaceExisting] = useState(false);
  const [uploadProgress, setUploadProgress] = useState<number | null>(null);
  const [uploadError, setUploadError] = useState<string | null>(null);

  const [searchTerm, setSearchTerm] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [fileTypeFilter, setFileTypeFilter] = useState("");
  const [inspectedDoc, setInspectedDoc] = useState<DocumentSummary | null>(null);

  const docsQuery = useQuery({
    queryKey: ["admin-documents", statusFilter, fileTypeFilter, searchTerm],
    queryFn: ({ signal }) =>
      adminService.listDocuments(
        {
          status: statusFilter || undefined,
          file_type: fileTypeFilter || undefined,
          search: searchTerm.trim() || undefined,
        },
        signal,
      ),
  });

  const uploadMutation = useMutation({
    mutationFn: ({ file, title, replace }: { file: File; title: string; replace: boolean }) =>
      adminService.uploadDocument(
        { file, title: title.trim() || undefined, replaceExisting: replace },
        (pct) => setUploadProgress(pct),
      ),
    onSuccess: (doc) => {
      setUploadProgress(null);
      setSelectedFile(null);
      setTitleInput("");
      setReplaceExisting(false);
      if (doc.status === "failed") {
        setUploadError(doc.error_message || "Document was stored but failed indexing.");
      } else {
        setUploadError(null);
      }
      void queryClient.invalidateQueries({ queryKey: ["admin-documents"] });
      void queryClient.invalidateQueries({ queryKey: ["admin-overview"] });
    },
    onError: (err) => {
      setUploadProgress(null);
      if (err instanceof ApiError && err.status === 409) {
        setUploadError(
          "A document with identical content already exists. Enable “Replace if duplicate content exists” below to re-upload.",
        );
      } else {
        setUploadError(getFriendlyErrorMessage(err, "Document upload failed."));
      }
    },
  });

  const reindexMutation = useMutation({
    mutationFn: (id: string) => adminService.reindexDocument(id),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["admin-documents"] });
      void queryClient.invalidateQueries({ queryKey: ["admin-overview"] });
    },
    onError: (err) => setUploadError(getFriendlyErrorMessage(err)),
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => adminService.deleteDocument(id),
    onSuccess: () => {
      setInspectedDoc(null);
      void queryClient.invalidateQueries({ queryKey: ["admin-documents"] });
      void queryClient.invalidateQueries({ queryKey: ["admin-overview"] });
    },
    onError: (err) => setUploadError(getFriendlyErrorMessage(err)),
  });

  const handleFileSelect = (file: File | null) => {
    setUploadError(null);
    if (!file) {
      setSelectedFile(null);
      return;
    }
    const ext = file.name.split(".").pop()?.toLowerCase() ?? "";
    if (!ALLOWED_EXTS.has(ext)) {
      setSelectedFile(null);
      setUploadError("Unsupported file extension. Only PDF, DOCX, and TXT files are accepted.");
      return;
    }
    if (file.size === 0) {
      setSelectedFile(null);
      setUploadError("Selected file is empty (0 bytes).");
      return;
    }
    if (file.size > MAX_UPLOAD_BYTES) {
      setSelectedFile(null);
      setUploadError(`File size (${formatBytes(file.size)}) exceeds the 15 MB upload limit.`);
      return;
    }
    setSelectedFile(file);
  };

  const handleUploadSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedFile) return;
    setUploadError(null);
    setUploadProgress(0);
    uploadMutation.mutate({ file: selectedFile, title: titleInput, replace: replaceExisting });
  };

  const docs = docsQuery.data?.items ?? [];

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight text-foreground">Document Knowledge Base</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Upload company PDF, DOCX, or TXT files (up to 15 MB) to extract, chunk, and index into vector storage.
        </p>
      </div>

      {/* Upload Form */}
      <Card className="p-5">
        <h2 className="mb-4 flex items-center gap-2 text-base font-semibold text-foreground">
          <Upload className="h-4 w-4 text-primary" aria-hidden="true" />
          Upload Knowledge Document
        </h2>

        {uploadError && <ErrorBanner title="Upload / processing issue" message={uploadError} className="mb-4" />}

        <form onSubmit={handleUploadSubmit} className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          <div className="space-y-1.5">
            <Label htmlFor="doc-file">File (PDF, DOCX, TXT • max 15 MB)</Label>
            <Input
              id="doc-file"
              type="file"
              accept=".pdf,.docx,.txt,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document,text/plain"
              onChange={(e) => handleFileSelect(e.target.files?.[0] ?? null)}
            />
            {selectedFile && (
              <p className="text-xs text-muted-foreground">
                Selected: {selectedFile.name} ({formatBytes(selectedFile.size)})
              </p>
            )}
          </div>

          <div className="space-y-1.5">
            <Label htmlFor="doc-title">Display title (optional)</Label>
            <Input
              id="doc-title"
              value={titleInput}
              onChange={(e) => setTitleInput(e.target.value)}
              placeholder="e.g. Employee Travel Policy 2025"
              maxLength={300}
            />
            <label className="mt-2 flex items-center gap-2 text-xs text-muted-foreground">
              <input
                type="checkbox"
                checked={replaceExisting}
                onChange={(e) => setReplaceExisting(e.target.checked)}
                className="rounded border-input"
              />
              Replace if duplicate content exists
            </label>
          </div>

          <div className="flex flex-col justify-end gap-2">
            <Button type="submit" disabled={!selectedFile || uploadMutation.isPending}>
              {uploadMutation.isPending ? (
                <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
              ) : (
                <Upload className="h-4 w-4" aria-hidden="true" />
              )}
              {uploadMutation.isPending ? "Uploading & Indexing..." : "Upload & Index"}
            </Button>
            {uploadProgress !== null && (
              <div className="space-y-1">
                <div className="h-2 w-full overflow-hidden rounded-full bg-muted">
                  <div
                    className="h-full bg-primary transition-all"
                    style={{ width: `${uploadProgress}%` }}
                  />
                </div>
                <p className="text-right text-[11px] text-muted-foreground">{uploadProgress}%</p>
              </div>
            )}
          </div>
        </form>
      </Card>

      {/* Filter Bar */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="relative flex-1 sm:max-w-xs">
          <Search className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
          <Input
            type="search"
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            placeholder="Search documents..."
            aria-label="Search documents"
            className="pl-8"
          />
        </div>
        <div className="flex flex-wrap gap-2">
          <select
            aria-label="Filter by status"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="h-10 rounded-md border border-input bg-background px-3 text-sm"
          >
            <option value="">All active statuses</option>
            <option value="indexed">Indexed</option>
            <option value="failed">Failed</option>
            <option value="processing">Processing</option>
          </select>
          <select
            aria-label="Filter by file type"
            value={fileTypeFilter}
            onChange={(e) => setFileTypeFilter(e.target.value)}
            className="h-10 rounded-md border border-input bg-background px-3 text-sm"
          >
            <option value="">All formats</option>
            <option value="pdf">PDF</option>
            <option value="docx">DOCX</option>
            <option value="txt">TXT</option>
          </select>
        </div>
      </div>

      {/* Document Table */}
      {docsQuery.isLoading ? (
        <Skeleton className="h-56 w-full" />
      ) : docsQuery.isError ? (
        <ErrorBanner
          message={getFriendlyErrorMessage(docsQuery.error)}
          onRetry={() => void docsQuery.refetch()}
        />
      ) : docs.length === 0 ? (
        <EmptyState
          icon={FileText}
          title="No documents found"
          description="Upload a PDF, DOCX, or TXT company document above to build the RAG knowledge base."
        />
      ) : (
        <Card className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-border bg-muted/50 text-xs uppercase text-muted-foreground">
              <tr>
                <th className="px-4 py-3">Document</th>
                <th className="px-4 py-3">Type</th>
                <th className="px-4 py-3">Size</th>
                <th className="px-4 py-3">Status</th>
                <th className="px-4 py-3">Chunks</th>
                <th className="px-4 py-3">Updated</th>
                <th className="px-4 py-3 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {docs.map((doc) => (
                <tr key={doc.id} className="hover:bg-muted/30">
                  <td className="px-4 py-3">
                    <p className="font-medium text-foreground">{doc.title}</p>
                    <p className="text-xs text-muted-foreground">{doc.original_filename}</p>
                    {doc.error_message && (
                      <p className="mt-1 text-xs text-destructive">{doc.error_message}</p>
                    )}
                  </td>
                  <td className="px-4 py-3 uppercase text-xs font-mono">{doc.file_type}</td>
                  <td className="px-4 py-3 text-xs">{formatBytes(doc.file_size)}</td>
                  <td className="px-4 py-3">
                    <Badge variant={statusVariant(doc.status)}>{doc.status}</Badge>
                  </td>
                  <td className="px-4 py-3 text-xs font-mono">{doc.chunk_count}</td>
                  <td className="px-4 py-3 text-xs text-muted-foreground">
                    {formatDateTime(doc.updated_at)}
                  </td>
                  <td className="px-4 py-3 text-right">
                    <div className="inline-flex items-center gap-1">
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => setInspectedDoc(doc)}
                        aria-label={`View ${doc.title}`}
                      >
                        <Eye className="h-3.5 w-3.5" />
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        disabled={reindexMutation.isPending}
                        onClick={() => reindexMutation.mutate(doc.id)}
                        aria-label={`Re-index ${doc.title}`}
                      >
                        <RefreshCw className="h-3.5 w-3.5" />
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        disabled={deleteMutation.isPending}
                        onClick={() => deleteMutation.mutate(doc.id)}
                        aria-label={`Delete ${doc.title}`}
                      >
                        <Trash2 className="h-3.5 w-3.5 text-destructive" />
                      </Button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}

      {/* Detail Dialog */}
      <Dialog
        open={inspectedDoc !== null}
        onClose={() => setInspectedDoc(null)}
        title={inspectedDoc?.title || "Document Details"}
      >
        {inspectedDoc && (
          <dl className="space-y-2 text-sm">
            <div className="flex justify-between gap-2">
              <dt className="text-muted-foreground">Filename</dt>
              <dd className="font-medium text-foreground">{inspectedDoc.original_filename}</dd>
            </div>
            <div className="flex justify-between gap-2">
              <dt className="text-muted-foreground">Status</dt>
              <dd>
                <Badge variant={statusVariant(inspectedDoc.status)}>{inspectedDoc.status}</Badge>
              </dd>
            </div>
            <div className="flex justify-between gap-2">
              <dt className="text-muted-foreground">Indexed Chunks</dt>
              <dd className="font-mono">{inspectedDoc.chunk_count}</dd>
            </div>
            <div className="flex justify-between gap-2">
              <dt className="text-muted-foreground">Indexed At</dt>
              <dd>{formatDateTime(inspectedDoc.indexed_at)}</dd>
            </div>
            <div>
              <dt className="text-muted-foreground">SHA-256 Checksum</dt>
              <dd className="mt-1 break-all rounded bg-muted p-2 font-mono text-xs">{inspectedDoc.checksum}</dd>
            </div>
            {inspectedDoc.error_message && (
              <div>
                <dt className="text-destructive font-medium">Processing Error</dt>
                <dd className="mt-1 rounded bg-destructive/10 p-2 text-xs text-destructive">
                  {inspectedDoc.error_message}
                </dd>
              </div>
            )}
          </dl>
        )}
      </Dialog>
    </div>
  );
}
