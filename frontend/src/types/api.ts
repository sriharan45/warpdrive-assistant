export type UserRole = "admin" | "employee";

export interface UserSummary {
  id: string;
  email: string;
  full_name: string;
  role: UserRole;
  is_active: boolean;
  created_at: string;
  last_login_at: string | null;
}

export interface LoginResponse {
  access_token: string | null;
  token_type: "bearer" | null;
  expires_in: number;
  user: UserSummary | null;
  tenant_provisioning_status?: string | null;
  mfa_required?: boolean;
  mfa_challenge_token?: string | null;
}

export interface MfaStatusResponse {
  mfa_enabled: boolean;
  enrolled_at: string | null;
  recovery_codes_remaining: number;
}

export interface MfaSetupResponse {
  secret: string;
  otpauth_uri: string;
}

export interface MfaConfirmResponse {
  mfa_enabled: boolean;
  recovery_codes: string[];
  session_invalidated: boolean;
  access_token: string;
  token_type: "bearer";
  expires_in: number;
  user: UserSummary;
}

export interface MfaDisableResponse {
  mfa_enabled: boolean;
  session_invalidated: boolean;
  access_token: string;
  token_type: "bearer";
  expires_in: number;
  user: UserSummary;
}

export interface MfaRecoveryRegenerateResponse {
  recovery_codes: string[];
  session_invalidated: boolean;
  access_token: string;
  token_type: "bearer";
  expires_in: number;
  user: UserSummary;
}

export interface DataDeletionCountsOut {
  dry_run: boolean;
  already_deleted: boolean;
  employee_id: string;
  conversations: number;
  messages: number;
  citations: number;
  feedback: number;
  permanent_memories: number;
  temporary_memories: number;
  private_notes: number;
  usage_events: number;
  refresh_tokens: number;
  invitations: number;
  tenant_provisioning_jobs: number;
  tenant_mappings: number;
  neon_project_id: string | null;
  neon_project_deleted: boolean;
}

export interface RefreshResponse {
  access_token: string;
  token_type: "bearer";
  expires_in: number;
}

export interface HealthResponse {
  status: string;
  model_loaded: boolean;
  ready: boolean;
  detail: string | null;
}

export type EmployeeEmailCheckStatus =
  | "activated"
  | "pending_activation"
  | "suspended"
  | "not_approved";

export interface EmployeeCheckEmailResponse {
  email: string;
  status: EmployeeEmailCheckStatus;
  expires_at?: string | null;
}

export type EmployeeLifecycleStatus =
  | "active"
  | "suspended"
  | "pending_activation"
  | "expired"
  | "revoked"
  | "locked";

export interface AdminEmployeeRecord {
  id: string;
  user_id: string | null;
  invitation_id: string | null;
  email: string;
  full_name: string | null;
  status: EmployeeLifecycleStatus;
  is_active: boolean;
  has_activation_code: boolean;
  expires_at: string | null;
  created_at: string;
  last_login_at: string | null;
}

export interface AdminEmployeeListResponse {
  items: AdminEmployeeRecord[];
  total: number;
}

export interface AdminEmployeeApproveResponse {
  employee: AdminEmployeeRecord;
  activation_code: string;
  expires_at: string;
  notice: string;
}

export type DocumentStatus = "uploaded" | "processing" | "indexed" | "failed" | "deleted";

export interface DocumentSummary {
  id: string;
  title: string;
  original_filename: string;
  file_type: "pdf" | "docx" | "txt";
  file_size: number;
  checksum: string;
  status: DocumentStatus;
  chunk_count: number;
  uploaded_by: string;
  created_at: string;
  updated_at: string;
  indexed_at: string | null;
  error_message: string | null;
}

export interface DocumentListResponse {
  items: DocumentSummary[];
  total: number;
}

export interface DocumentDeleteResponse {
  deleted: boolean;
  id: string;
  chunks_removed: number;
}

export interface DocxInlineRun {
  text: string;
  bold: boolean;
  italic: boolean;
  underline: boolean;
}

export interface DocxPreviewBlock {
  kind: "heading" | "paragraph" | "list_item" | "table";
  level: number | null;
  ordered: boolean | null;
  runs: DocxInlineRun[];
  rows: string[][];
}

export interface DocumentOriginalPreviewResponse {
  id: string;
  title: string;
  original_filename: string;
  file_type: "pdf" | "docx" | "txt";
  file_size: number;
  content_type: string;
  page_count: number | null;
  raw_text: string | null;
  docx_blocks: DocxPreviewBlock[] | null;
}

export interface DocumentExtractedChunkOut {
  id: string;
  chunk_index: number;
  page_number: number | null;
  section_heading: string | null;
  token_count: number;
  content: string;
}

export interface DocumentExtractedTextResponse {
  id: string;
  title: string;
  original_filename: string;
  file_type: "pdf" | "docx" | "txt";
  status: DocumentStatus;
  total_chunks: number;
  chunks: DocumentExtractedChunkOut[];
}

export interface CitationOut {
  id: string;
  document_id: string;
  document_title: string;
  chunk_id: string;
  original_filename: string;
  page_number: number | null;
  supporting_excerpt: string;
  source_relevance_score: number;
}

export type FeedbackRating = "helpful" | "unhelpful";

export interface FeedbackOut {
  id: string;
  message_id: string;
  employee_id: string;
  rating: FeedbackRating;
  reason: string | null;
  created_at: string;
  updated_at: string;
}

export interface ChatAskResponse {
  conversation_id: string;
  conversation_title: string;
  user_message_id: string;
  assistant_message_id: string;
  answer: string;
  grounded: boolean;
  citations: CitationOut[];
  provider: string;
  model_name: string;
  latency_ms: number;
  input_tokens: number | null;
  output_tokens: number | null;
  context_truncated: boolean;
  created_at: string;
}

export interface ConversationSummary {
  id: string;
  title: string;
  message_count: number;
  created_at: string;
  updated_at: string;
}

export interface ConversationListResponse {
  items: ConversationSummary[];
  total: number;
}

export interface ChatMessageOut {
  id: string;
  role: "user" | "assistant";
  content: string;
  provider: string | null;
  model_name: string | null;
  latency_ms: number | null;
  token_usage: Record<string, unknown> | null;
  citations: CitationOut[];
  feedback: FeedbackOut | null;
  created_at: string;
}

export interface ConversationDetailResponse {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  messages: ChatMessageOut[];
}

export interface ConversationDeleteResponse {
  deleted: boolean;
  id: string;
  deleted_at: string;
  retained_for_admin_audit: boolean;
  detail: string;
}

export interface AdminConversationSummary {
  id: string;
  employee_id: string;
  employee_email: string;
  employee_name: string;
  title: string;
  message_count: number;
  created_at: string;
  updated_at: string;
  deleted_at: string | null;
}

export interface AdminConversationListResponse {
  items: AdminConversationSummary[];
  total: number;
}

export interface AdminConversationDetailResponse extends AdminConversationSummary {
  messages: ChatMessageOut[];
}

export interface AdminFeedbackItem {
  id: string;
  message_id: string;
  conversation_id: string;
  employee_id: string;
  employee_email: string;
  rating: FeedbackRating;
  reason: string | null;
  assistant_excerpt: string;
  provider: string | null;
  model_name: string | null;
  created_at: string;
}

export interface AdminFeedbackListResponse {
  items: AdminFeedbackItem[];
  total: number;
}

export interface AdminUsageEventOut {
  id: string;
  employee_id: string;
  employee_email: string;
  conversation_id: string | null;
  message_id: string | null;
  provider: string;
  model_name: string;
  input_tokens: number | null;
  output_tokens: number | null;
  latency_ms: number;
  status: string;
  created_at: string;
}

export interface AdminUsageSummary {
  total_requests: number;
  success_count: number;
  no_evidence_count: number;
  error_count: number;
  rate_limited_count: number;
  timeout_count: number;
  total_input_tokens: number;
  total_output_tokens: number;
  avg_latency_ms: number | null;
}

export interface AdminUsageResponse {
  summary: AdminUsageSummary;
  items: AdminUsageEventOut[];
  total: number;
}

export interface RecentActivityOut {
  id: string;
  action: string;
  target_type: string | null;
  target_id: string | null;
  actor_email: string | null;
  created_at: string;
  metadata: Record<string, unknown>;
}

export interface AdminOverviewResponse {
  total_employees: number;
  active_employees: number;
  suspended_employees: number;
  pending_activation_employees: number;
  total_documents: number;
  indexed_documents: number;
  failed_documents: number;
  total_questions: number;
  helpful_feedback_count: number;
  unhelpful_feedback_count: number;
  recent_activity: RecentActivityOut[];
}

export interface AdminAnalyticsResponse {
  questions_per_day: Array<{
    date: string;
    questions: number;
    avg_latency_ms: number | null;
  }>;
  feedback_summary: {
    helpful: number;
    unhelpful: number;
    total: number;
  };
  employee_summary: {
    active: number;
    suspended: number;
    pending_activation: number;
  };
  document_summary: {
    indexed: number;
    failed: number;
    processing: number;
    uploaded: number;
    deleted: number;
    by_file_type: Record<string, number>;
  };
  provider_usage: Array<{
    provider: string;
    model_name: string;
    requests: number;
    success_count: number;
    no_evidence_count: number;
    error_count: number;
    avg_latency_ms: number | null;
    total_input_tokens: number;
    total_output_tokens: number;
  }>;
}

export interface AdminSafeSettingsResponse {
  llm_provider: string;
  gemini_model: string;
  gemini_configured: boolean;
  llm_ready: boolean;
  embedding_provider: string;
  embedding_model: string;
  embedding_dimension: number;
  document_storage_provider: string;
  r2_configured: boolean;
  max_upload_file_bytes: number;
  chunk_size: number;
  chunk_overlap: number;
  rag_top_k: number;
  rag_min_similarity: number;
  rag_max_context_chars: number;
  max_output_tokens: number;
  gemini_timeout_seconds: number;
  chat_max_question_chars: number;
  chat_rate_limit_max_requests: number;
  chat_rate_limit_window_seconds: number;
  tinylm_loaded: boolean;
}
