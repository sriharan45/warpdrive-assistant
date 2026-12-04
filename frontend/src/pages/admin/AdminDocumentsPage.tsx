import React, { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, Eye, FileText, Info, Loader2, RefreshCw, Search, Trash2, Upload } from "lucide-react";
import { EmptyState, ErrorBanner } from "@/components/StateFeedback";
import { Badge, Button, Card, Dialog, Input, Label, Skeleton } from "@/components/ui";
import { adminService } from "@/services/adminService";
import { ApiError, getFriendlyErrorMessage } from "@/services/apiClient";
import type {
  DocumentExtractedTextResponse,
  DocumentOriginalPreviewResponse,
  DocumentSummary,
  DocxInlineRun,
  DocxPreviewBlock,
} from "@/types/api";
import { formatBytes, formatDateTime } from "@/utils/format";

const MAX_UPLOAD_BYTES = 15 * 1024 * 1024;
const ALLOWED_EXTS = new Set(["pdf", "docx", "txt"]);

function statusVariant(status: DocumentSummary["status"]) {
  if (status === "indexed") return "success" as const;
  if (status === "failed") return "destructive" as const;
  if (status === "processing" || status === "uploaded") return "warning" as const;
  return "neutral" as const;
}

function renderDocxRuns(runs: DocxInlineRun[], keyPrefix: string) {
  return runs.map((run, idx) => {
    let content: React.ReactNode = run.text;
    if (run.bold) content = <strong>{content}</strong>;
    if (run.italic) content = <em>{content}</em>;
    if (run.underline) content = <span className="underline">{content}</span>;
    return <React.Fragment key={`${keyPrefix}-r${idx}`}>{content}</React.Fragment>;
  });
}

function renderDocxBlocks(blocks: DocxPreviewBlock[]) {
  const elements: React.ReactNode[] = [];
  let i = 0;

  while (i < blocks.length) {
    const block = blocks[i];
    if (block.kind === "list_item") {
      const ordered = Boolean(block.ordered);
      const listItems: DocxPreviewBlock[] = [];
      while (i < blocks.length && blocks[i].kind === "list_item" && Boolean(blocks[i].ordered) === ordered) {
        listItems.push(blocks[i]);
        i += 1;
      }
      const ListTag = ordered ? "ol" : "ul";
      elements.push(
        <ListTag
          key={`list-${i}`}
          className={ordered ? "list-decimal space-y-1.5 pl-6 text-sm" : "list-disc space-y-1.5 pl-6 text-sm"}
        >
          {listItems.map((item, idx) => (
            <li key={`li-${i}-${idx}`}>{renderDocxRuns(item.runs, `li-${i}-${idx}`)}</li>
          ))}
        </ListTag>,
      );
      continue;
    }

    if (block.kind === "heading") {
      const level = block.level ?? 2;
      const Tag = level <= 2 ? "h3" : "h4";
      elements.push(
        <Tag
          key={`h-${i}`}
          className={level <= 2 ? "pt-2 text-base font-bold text-foreground" : "pt-1.5 text-sm font-semibold text-foreground"}
        >
          {renderDocxRuns(block.runs, `h-${i}`)}
        </Tag>,
      );
    } else if (block.kind === "table") {
      elements.push(
        <div key={`tbl-${i}`} className="overflow-x-auto rounded-md border border-border">
          <table className="w-full border-collapse text-left text-xs">
            <tbody>
              {block.rows.map((row, rIdx) => (
                <tr key={`row-${rIdx}`} className={rIdx === 0 ? "bg-muted/60 font-semibold" : "border-t border-border"}>
                  {row.map((cell, cIdx) => (
                    <td key={`cell-${cIdx}`} className="border-r border-border px-3 py-2 last:border-r-0">
                      {cell}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>,
      );
    } else {
      elements.push(
        <p key={`p-${i}`} className="text-sm leading-relaxed text-foreground">
          {renderDocxRuns(block.runs, `p-${i}`)}
        </p>,
      );
    }
    i += 1;
  }

  return elements;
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

  const [previewDoc, setPreviewDoc] = useState<DocumentSummary | null>(null);
  const [previewData, setPreviewData] = useState<DocumentOriginalPreviewResponse | null>(null);
  const [previewPdfUrl, setPreviewPdfUrl] = useState<string | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [downloadingId, setDownloadingId] = useState<string | null>(null);

  const [extractedDoc, setExtractedDoc] = useState<DocumentSummary | null>(null);
  const [extractedData, setExtractedData] = useState<DocumentExtractedTextResponse | null>(null);
  const [extractedLoading, setExtractedLoading] = useState(false);
  const [extractedError, setExtractedError] = useState<string | null>(null);

  useEffect(() => {
    return () => {
      if (previewPdfUrl && typeof URL.revokeObjectURL === "function") {
        URL.revokeObjectURL(previewPdfUrl);
      }
    };
  }, [previewPdfUrl]);

  const closePreviewModal = () => {
    setPreviewDoc(null);
    setPreviewData(null);
    setPreviewError(null);
    setPreviewPdfUrl((prev) => {
      if (prev && typeof URL.revokeObjectURL === "function") {
        URL.revokeObjectURL(prev);
      }
      return null;
    });
  };

  const handleOpenPreview = async (doc: DocumentSummary) => {
    setPreviewDoc(doc);
    setPreviewData(null);
    setPreviewError(null);
    setPreviewPdfUrl((prev) => {
      if (prev && typeof URL.revokeObjectURL === "function") {
        URL.revokeObjectURL(prev);
      }
      return null;
    });
    setPreviewLoading(true);
    try {
      const meta = await adminService.previewOriginalDocument(doc.id);
      setPreviewData(meta);
      if (doc.file_type === "pdf") {
        const { blob } = await adminService.fetchOriginalDocumentBlob(doc.id, "inline");
        if (typeof URL.createObjectURL === "function") {
          setPreviewPdfUrl(URL.createObjectURL(blob));
        }
      }
    } catch (err) {
      setPreviewError(
        getFriendlyErrorMessage(err, "Original document file is unavailable in storage."),
      );
    } finally {
      setPreviewLoading(false);
    }
  };

  const handleDownloadOriginal = async (doc: DocumentSummary) => {
    setUploadError(null);
    setDownloadingId(doc.id);
    try {
      const { blob } = await adminService.fetchOriginalDocumentBlob(doc.id, "download");
      if (typeof URL.createObjectURL === "function") {
        const objectUrl = URL.createObjectURL(blob);
        const anchor = document.createElement("a");
        anchor.href = objectUrl;
        anchor.download = doc.original_filename;
        document.body.appendChild(anchor);
        anchor.click();
        document.body.removeChild(anchor);
        URL.revokeObjectURL(objectUrl);
      }
    } catch (err) {
      setUploadError(
        getFriendlyErrorMessage(err, "Original uploaded document could not be downloaded."),
      );
    } finally {
      setDownloadingId(null);
    }
  };

  const handleOpenExtractedText = async (doc: DocumentSummary) => {
    setExtractedDoc(doc);
    setExtractedData(null);
    setExtractedError(null);
    setExtractedLoading(true);
    try {
      const res = await adminService.getDocumentExtractedText(doc.id);
      setExtractedData(res);
    } catch (err) {
      setExtractedError(getFriendlyErrorMessage(err, "Unable to load extracted chunks."));
    } finally {
      setExtractedLoading(false);
    }
  };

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
                    <div className="flex flex-wrap items-center justify-end gap-1.5">
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => void handleOpenPreview(doc)}
                        aria-label={`Preview Original ${doc.title}`}
                      >
                        <Eye className="h-3.5 w-3.5" aria-hidden="true" />
                        Preview Original
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={downloadingId === doc.id}
                        onClick={() => void handleDownloadOriginal(doc)}
                        aria-label={`Download Original ${doc.title}`}
                      >
                        {downloadingId === doc.id ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                        ) : (
                          <Download className="h-3.5 w-3.5" aria-hidden="true" />
                        )}
                        Download Original
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => void handleOpenExtractedText(doc)}
                        aria-label={`View Extracted Text ${doc.title}`}
                      >
                        <FileText className="h-3.5 w-3.5" aria-hidden="true" />
                        View Extracted Text
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => setInspectedDoc(doc)}
                        aria-label={`View ${doc.title}`}
                      >
                        <Info className="h-3.5 w-3.5" />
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

      {/* Original Document Preview Dialog */}
      <Dialog
        open={previewDoc !== null}
        onClose={closePreviewModal}
        size="xl"
        title={previewDoc ? `Original Preview — ${previewDoc.title}` : "Original Preview"}
        description={
          previewDoc
            ? `${previewDoc.original_filename} (${previewDoc.file_type.toUpperCase()} • ${formatBytes(previewDoc.file_size)})`
            : undefined
        }
      >
        {previewDoc && (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-3">
              <div className="flex items-center gap-2 text-xs text-muted-foreground">
                <Badge variant="neutral">{previewDoc.file_type.toUpperCase()}</Badge>
                {previewData?.page_count !== null && previewData?.page_count !== undefined && (
                  <span>{previewData.page_count} page{previewData.page_count === 1 ? "" : "s"}</span>
                )}
              </div>
              <Button
                size="sm"
                variant="outline"
                disabled={downloadingId === previewDoc.id}
                onClick={() => void handleDownloadOriginal(previewDoc)}
              >
                <Download className="h-3.5 w-3.5" aria-hidden="true" />
                Download Original
              </Button>
            </div>

            {previewLoading ? (
              <Skeleton className="h-72 w-full" />
            ) : previewError ? (
              <ErrorBanner title="Original file unavailable" message={previewError} />
            ) : previewData?.file_type === "pdf" ? (
              previewPdfUrl ? (
                <iframe
                  src={previewPdfUrl}
                  title={`Original PDF preview: ${previewDoc.original_filename}`}
                  className="h-[68vh] w-full rounded-lg border border-border bg-white"
                />
              ) : (
                <p className="rounded-lg border border-border bg-muted/40 p-4 text-sm text-muted-foreground">
                  Embedded PDF rendering is unavailable in this environment. Use Download Original above to open {previewDoc.original_filename}.
                </p>
              )
            ) : previewData?.file_type === "docx" ? (
              <div className="max-h-[68vh] space-y-3 overflow-y-auto rounded-lg border border-border bg-background p-5">
                {previewData.docx_blocks && previewData.docx_blocks.length > 0 ? (
                  renderDocxBlocks(previewData.docx_blocks)
                ) : (
                  <p className="text-sm text-muted-foreground">This DOCX document contains no readable blocks.</p>
                )}
              </div>
            ) : previewData?.file_type === "txt" ? (
              <pre className="max-h-[68vh] overflow-auto whitespace-pre-wrap rounded-lg border border-border bg-muted/40 p-4 font-mono text-xs leading-relaxed text-foreground">
                {previewData.raw_text}
              </pre>
            ) : null}
          </div>
        )}
      </Dialog>

      {/* Extracted Chunks Dialog */}
      <Dialog
        open={extractedDoc !== null}
        onClose={() => {
          setExtractedDoc(null);
          setExtractedData(null);
          setExtractedError(null);
        }}
        size="xl"
        title={extractedDoc ? `Extracted Text — ${extractedDoc.title}` : "Extracted Text"}
        description={
          extractedDoc
            ? `Indexed chunks extracted for RAG search from ${extractedDoc.original_filename}`
            : undefined
        }
      >
        {extractedDoc && (
          <div className="space-y-4">
            {extractedLoading ? (
              <Skeleton className="h-64 w-full" />
            ) : extractedError ? (
              <ErrorBanner title="Unable to load extracted chunks" message={extractedError} />
            ) : extractedData && extractedData.chunks.length === 0 ? (
              <p className="rounded-lg border border-border bg-muted/40 p-4 text-sm text-muted-foreground">
                No indexed extracted text chunks are stored for this document.
              </p>
            ) : extractedData ? (
              <div className="max-h-[68vh] space-y-3 overflow-y-auto pr-1">
                <p className="text-xs font-medium text-muted-foreground">
                  Showing {extractedData.total_chunks} indexed chunk{extractedData.total_chunks === 1 ? "" : "s"}
                </p>
                {extractedData.chunks.map((chunk) => (
                  <div key={chunk.id} className="rounded-lg border border-border bg-muted/30 p-3.5">
                    <div className="mb-2 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                      <Badge variant="neutral">Chunk #{chunk.chunk_index + 1}</Badge>
                      {chunk.page_number !== null && <span>Page {chunk.page_number}</span>}
                      {chunk.section_heading && <span className="font-medium text-foreground">{chunk.section_heading}</span>}
                      <span className="ml-auto font-mono">{chunk.token_count} tokens</span>
                    </div>
                    <p className="whitespace-pre-wrap text-sm leading-relaxed text-foreground">
                      {chunk.content}
                    </p>
                  </div>
                ))}
              </div>
            ) : null}
          </div>
        )}
      </Dialog>
    </div>
  );
}
