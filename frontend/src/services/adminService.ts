import { apiRequest, apiRequestBlob, uploadDocumentWithProgress } from "@/services/apiClient";
import type {
  AdminAnalyticsResponse,
  AdminConversationDetailResponse,
  AdminConversationListResponse,
  AdminEmployeeApproveResponse,
  AdminEmployeeListResponse,
  AdminEmployeeRecord,
  AdminFeedbackListResponse,
  AdminOverviewResponse,
  AdminSafeSettingsResponse,
  AdminUsageResponse,
  DataDeletionCountsOut,
  DocumentDeleteResponse,
  DocumentExtractedTextResponse,
  DocumentListResponse,
  DocumentOriginalPreviewResponse,
  DocumentSummary,
} from "@/types/api";

export const adminService = {
  getOverview(signal?: AbortSignal): Promise<AdminOverviewResponse> {
    return apiRequest<AdminOverviewResponse>("/api/admin/overview", { signal });
  },

  getAnalytics(signal?: AbortSignal): Promise<AdminAnalyticsResponse> {
    return apiRequest<AdminAnalyticsResponse>("/api/admin/analytics", { signal });
  },

  getSettings(signal?: AbortSignal): Promise<AdminSafeSettingsResponse> {
    return apiRequest<AdminSafeSettingsResponse>("/api/admin/settings", { signal });
  },

  listDocuments(
    params: { status?: string; file_type?: string; search?: string; limit?: number; offset?: number } = {},
    signal?: AbortSignal,
  ): Promise<DocumentListResponse> {
    const qs = new URLSearchParams();
    if (params.status) qs.set("status", params.status);
    if (params.file_type) qs.set("file_type", params.file_type);
    if (params.search) qs.set("search", params.search);
    qs.set("limit", String(params.limit ?? 100));
    qs.set("offset", String(params.offset ?? 0));
    return apiRequest<DocumentListResponse>(`/api/admin/documents?${qs.toString()}`, { signal });
  },

  uploadDocument: uploadDocumentWithProgress,

  previewOriginalDocument(documentId: string, signal?: AbortSignal): Promise<DocumentOriginalPreviewResponse> {
    return apiRequest<DocumentOriginalPreviewResponse>(
      `/api/admin/documents/${documentId}/preview`,
      { signal },
    );
  },

  fetchOriginalDocumentBlob(
    documentId: string,
    mode: "inline" | "download" = "inline",
    signal?: AbortSignal,
  ): Promise<{ blob: Blob; contentType: string }> {
    const endpoint = mode === "download" ? "download" : "original";
    return apiRequestBlob(`/api/admin/documents/${documentId}/${endpoint}`, { signal });
  },

  getDocumentExtractedText(documentId: string, signal?: AbortSignal): Promise<DocumentExtractedTextResponse> {
    return apiRequest<DocumentExtractedTextResponse>(
      `/api/admin/documents/${documentId}/extracted-text`,
      { signal },
    );
  },

  reindexDocument(documentId: string): Promise<DocumentSummary> {
    return apiRequest<DocumentSummary>(`/api/admin/documents/${documentId}/reindex`, {
      method: "POST",
    });
  },

  deleteDocument(documentId: string): Promise<DocumentDeleteResponse> {
    return apiRequest<DocumentDeleteResponse>(`/api/admin/documents/${documentId}`, {
      method: "DELETE",
    });
  },

  listEmployees(
    params: { status?: string; search?: string; limit?: number; offset?: number } = {},
    signal?: AbortSignal,
  ): Promise<AdminEmployeeListResponse> {
    const qs = new URLSearchParams();
    if (params.status) qs.set("status", params.status);
    if (params.search) qs.set("search", params.search);
    qs.set("limit", String(params.limit ?? 200));
    qs.set("offset", String(params.offset ?? 0));
    return apiRequest<AdminEmployeeListResponse>(`/api/admin/employees?${qs.toString()}`, { signal });
  },

  generateInvitation(email: string): Promise<AdminEmployeeApproveResponse> {
    return apiRequest<AdminEmployeeApproveResponse>("/api/admin/employees/invitations", {
      method: "POST",
      body: { email },
    });
  },

  approveEmployee(email: string): Promise<AdminEmployeeApproveResponse> {
    return apiRequest<AdminEmployeeApproveResponse>("/api/admin/employees/approve", {
      method: "POST",
      body: { email },
    });
  },

  regenerateEmployeeInvitation(invitationId: string): Promise<AdminEmployeeApproveResponse> {
    return apiRequest<AdminEmployeeApproveResponse>(
      `/api/admin/employees/invitations/${invitationId}/regenerate`,
      { method: "POST" },
    );
  },

  revokeEmployeeActivation(invitationId: string): Promise<AdminEmployeeRecord> {
    return apiRequest<AdminEmployeeRecord>(`/api/admin/employees/invitations/${invitationId}/revoke`, {
      method: "POST",
    });
  },

  suspendEmployee(userId: string): Promise<AdminEmployeeRecord> {
    return apiRequest<AdminEmployeeRecord>(`/api/admin/employees/${userId}/suspend`, {
      method: "POST",
    });
  },

  reactivateEmployee(userId: string): Promise<AdminEmployeeRecord> {
    return apiRequest<AdminEmployeeRecord>(`/api/admin/employees/${userId}/reactivate`, {
      method: "POST",
    });
  },

  offboardEmployee(
    userId: string,
    options: {
      dry_run?: boolean;
      delete_neon_project?: boolean;
      anonymize_audit_metadata?: boolean;
    } = {},
  ): Promise<DataDeletionCountsOut> {
    return apiRequest<DataDeletionCountsOut>(`/api/admin/employees/${userId}/offboard`, {
      method: "POST",
      body: {
        dry_run: options.dry_run ?? true,
        delete_neon_project: options.delete_neon_project ?? false,
        anonymize_audit_metadata: options.anonymize_audit_metadata ?? true,
      },
    });
  },

  listConversations(
    params: {
      employee_id?: string;
      search?: string;
      date_from?: string;
      date_to?: string;
      include_deleted?: boolean;
      limit?: number;
      offset?: number;
    } = {},
    signal?: AbortSignal,
  ): Promise<AdminConversationListResponse> {
    const qs = new URLSearchParams();
    if (params.employee_id) qs.set("employee_id", params.employee_id);
    if (params.search) qs.set("search", params.search);
    if (params.date_from) qs.set("date_from", params.date_from);
    if (params.date_to) qs.set("date_to", params.date_to);
    qs.set("include_deleted", String(params.include_deleted ?? true));
    qs.set("limit", String(params.limit ?? 50));
    qs.set("offset", String(params.offset ?? 0));
    return apiRequest<AdminConversationListResponse>(`/api/admin/conversations?${qs.toString()}`, {
      signal,
    });
  },

  getConversationDetail(conversationId: string, signal?: AbortSignal): Promise<AdminConversationDetailResponse> {
    return apiRequest<AdminConversationDetailResponse>(
      `/api/admin/conversations/${conversationId}`,
      { signal },
    );
  },

  listFeedback(
    params: { rating?: string; employee_id?: string; date_from?: string; date_to?: string; limit?: number; offset?: number } = {},
    signal?: AbortSignal,
  ): Promise<AdminFeedbackListResponse> {
    const qs = new URLSearchParams();
    if (params.rating) qs.set("rating", params.rating);
    if (params.employee_id) qs.set("employee_id", params.employee_id);
    if (params.date_from) qs.set("date_from", params.date_from);
    if (params.date_to) qs.set("date_to", params.date_to);
    qs.set("limit", String(params.limit ?? 50));
    qs.set("offset", String(params.offset ?? 0));
    return apiRequest<AdminFeedbackListResponse>(`/api/admin/feedback?${qs.toString()}`, { signal });
  },

  getUsage(
    params: { employee_id?: string; provider?: string; status?: string; limit?: number; offset?: number } = {},
    signal?: AbortSignal,
  ): Promise<AdminUsageResponse> {
    const qs = new URLSearchParams();
    if (params.employee_id) qs.set("employee_id", params.employee_id);
    if (params.provider) qs.set("provider", params.provider);
    if (params.status) qs.set("status", params.status);
    qs.set("limit", String(params.limit ?? 50));
    qs.set("offset", String(params.offset ?? 0));
    return apiRequest<AdminUsageResponse>(`/api/admin/usage?${qs.toString()}`, { signal });
  },
};
