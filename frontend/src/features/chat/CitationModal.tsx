import { FileText } from "lucide-react";
import { Badge, Dialog } from "@/components/ui";
import type { CitationOut } from "@/types/api";

export function CitationModal({
  citation,
  onClose,
}: {
  citation: CitationOut | null;
  onClose: () => void;
}) {
  return (
    <Dialog
      open={citation !== null}
      onClose={onClose}
      title={citation?.document_title || "Source Citation"}
      description={
        citation
          ? `${citation.original_filename}${citation.page_number ? ` • Page ${citation.page_number}` : ""}`
          : undefined
      }
    >
      {citation && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <Badge variant="default">
              <FileText className="mr-1 h-3 w-3" aria-hidden="true" />
              Match {(citation.source_relevance_score * 100).toFixed(1)}%
            </Badge>
            <Badge variant="neutral">Chunk {citation.chunk_id.slice(0, 8)}</Badge>
          </div>
          <div className="rounded-lg border border-border bg-muted/40 p-4 text-sm leading-relaxed text-foreground">
            {citation.supporting_excerpt}
          </div>
          <p className="text-xs text-muted-foreground">
            Document ID: <span className="font-mono">{citation.document_id}</span>
          </p>
        </div>
      )}
    </Dialog>
  );
}
