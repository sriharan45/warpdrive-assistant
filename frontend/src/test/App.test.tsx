import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider, useAuth } from "@/app/AuthContext";
import { ThemeProvider } from "@/app/ThemeContext";
import { AppRoutes } from "@/App";
import { MarkdownMessage } from "@/components/MarkdownMessage";
import { ApiError, apiRequest, getFriendlyErrorMessage, setAccessToken } from "@/services/apiClient";


function SecuritySessionActions() {
  const { user, logout } = useAuth();
  return (
    <div>
      <span>{user ? "Authenticated test employee" : "Signed out"}</span>
      <button onClick={() => void apiRequest("/api/security-cache-test").catch(() => undefined)}>
        Trigger expired request
      </button>
      <button onClick={() => void logout()}>Sign out test session</button>
    </div>
  );
}

function renderAppAt(initialEntries: string[]) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <ThemeProvider>
        <AuthProvider>
          <MemoryRouter initialEntries={initialEntries}>
            <AppRoutes />
          </MemoryRouter>
        </AuthProvider>
      </ThemeProvider>
    </QueryClientProvider>,
  );
}

describe("WarpDrive Assistant Frontend", () => {
  beforeEach(() => {
    window.localStorage.clear();
    document.documentElement.classList.remove("dark");
    setAccessToken(null);
    vi.restoreAllMocks();
  });

  afterEach(() => {
    cleanup();
  });

  it("renders landing page without self-registration and persists dark/light theme", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(null, { status: 401 }));
    const user = userEvent.setup();
    renderAppAt(["/"]);

    expect(screen.queryByText(/Enterprise RAG Knowledge Assistant/i)).not.toBeInTheDocument();
    expect(
      screen.queryByText(/Whether you have questions about leave policies/i),
    ).not.toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: /Welcome! I'm your WarpDrive Knowledge Assistant\./i }),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/internal policies, employee handbooks, HR guidelines, and IT procedures/i),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Your questions\. Your company's knowledge\. Clear and trusted answers\./i),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Access is invitation-only and requires administrator approval\. Public self-registration is disabled\./i),
    ).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: /^Admin Login$/i })).toHaveLength(1);
    expect(screen.getAllByRole("link", { name: /^Employee Login$/i })).toHaveLength(1);
    expect(screen.queryByRole("link", { name: /Employee Portal Sign In/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Administrator Console/i })).not.toBeInTheDocument();
    expect(screen.getByText(/Privacy & Security Architecture/i)).toBeInTheDocument();
    const featuresHeading = screen.getByRole("heading", {
      name: /Built for trustworthy workplace knowledge retrieval/i,
    });
    expect(featuresHeading.parentElement?.className).not.toContain("max-w-2xl");
    const empLink = screen.getByRole("link", { name: /^Employee Login$/i });
    const admLink = screen.getByRole("link", { name: /^Admin Login$/i });
    expect(empLink.className).toBe(admLink.className);
    for (const loginLink of [empLink, admLink]) {
      expect(loginLink.className).toContain("bg-purple-50");
      expect(loginLink.className).toContain("border-purple-200");
      expect(loginLink.className).toContain("text-purple-700");
      expect(loginLink.className).toContain("hover:bg-purple-100");
      expect(loginLink.className).toContain("hover:shadow-md");
      expect(loginLink.className).toContain("duration-200");
      expect(loginLink.className).toContain("focus-visible:ring-2");
    }
    expect(screen.queryByRole("link", { name: /sign up|register/i })).not.toBeInTheDocument();

    const toggle = screen.getByRole("button", { name: /switch to dark theme/i });
    await user.click(toggle);
    expect(document.documentElement.classList.contains("dark")).toBe(true);
    expect(window.localStorage.getItem("warpdrive_ui_theme")).toBe("dark");
  });

  it("protects admin routes when unauthenticated or when signed in as employee", async () => {
    // 1. Unauthenticated -> redirects to Admin Login
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(null, { status: 401 }));
    renderAppAt(["/admin/overview"]);
    await waitFor(() => {
      expect(screen.getByRole("heading", { name: /Administrator Login/i })).toBeInTheDocument();
    });

    cleanup();

    // 2. Employee role visiting /admin/overview -> renders Unauthorized Workspace
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/api/auth/refresh")) {
        return new Response(
          JSON.stringify({ access_token: "emp-jwt", token_type: "bearer", expires_in: 900 }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/auth/me")) {
        return new Response(
          JSON.stringify({
            id: "u-emp",
            email: "emp@warp.test",
            full_name: "Bob Employee",
            role: "employee",
            is_active: true,
            created_at: "2026-12-02T00:00:00Z",
          }),
          { status: 200 },
        );
      }
      return new Response(null, { status: 404 });
    });

    renderAppAt(["/admin/overview"]);
    await waitFor(() => {
      expect(screen.getByText(/Unauthorized Workspace/i)).toBeInTheDocument();
    });
  });

  it("handles Admin login with password toggle and redirects to Admin Overview", async () => {
    const user = userEvent.setup();
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/api/auth/refresh")) return new Response(null, { status: 401 });
      if (url.endsWith("/api/auth/login")) {
        return new Response(
          JSON.stringify({
            access_token: "adm-jwt",
            refresh_token: "adm-ref",
            token_type: "bearer",
            expires_in: 900,
            user: {
              id: "u-adm",
              email: "admin@warp.test",
              full_name: "Alice Admin",
              role: "admin",
              is_active: true,
              created_at: "2026-12-02T00:00:00Z",
            },
          }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/admin/overview")) {
        return new Response(
          JSON.stringify({
            total_employees: 4,
            active_employees: 3,
            suspended_employees: 0,
            pending_activation_employees: 1,
            total_documents: 6,
            indexed_documents: 6,
            failed_documents: 0,
            total_questions: 12,
            helpful_feedback_count: 8,
            unhelpful_feedback_count: 1,
            recent_activity: [],
          }),
          { status: 200 },
        );
      }
      return new Response(null, { status: 404 });
    });

    renderAppAt(["/login/admin"]);
    await waitFor(() => expect(screen.getByLabelText(/Email address/i)).toBeInTheDocument());
    const adminBackLink = screen.getByRole("link", { name: /← Back to Home/i });
    expect(adminBackLink).toHaveAttribute("href", "/");
    expect(document.querySelector("header")?.textContent).not.toContain("← Back to Home");
    expect(document.querySelector("header")?.nextElementSibling?.textContent).toContain("← Back to Home");

    const pwdInput = screen.getByLabelText(/^Password$/i);
    expect(pwdInput).toHaveAttribute("type", "password");
    await user.click(screen.getByRole("button", { name: /Show password/i }));
    expect(pwdInput).toHaveAttribute("type", "text");

    await user.type(screen.getByLabelText(/Email address/i), "admin@warp.test");
    await user.type(pwdInput, "StrongAdmin123");
    await user.click(screen.getByRole("button", { name: /Sign In to Admin Console/i }));

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: /Workspace Overview/i })).toBeInTheDocument();
    });
    expect(screen.getByText("12")).toBeInTheDocument();
  });

  it("drives step-by-step Employee approval check, first-time activation, chat, citations, and feedback", async () => {
    const user = userEvent.setup();
    let activeMessages: Array<Record<string, unknown>> = [];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.endsWith("/api/auth/refresh")) return new Response(null, { status: 401 });
      if (url.endsWith("/api/auth/employee/check-email")) {
        const body = JSON.parse(String(init?.body)) as { email: string };
        if (body.email === "denied@warp.test") {
          return new Response(JSON.stringify({ email: body.email, status: "not_approved" }), { status: 200 });
        }
        return new Response(
          JSON.stringify({ email: body.email, status: "pending_activation", expires_at: "2026-12-05T00:00:00Z" }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/auth/employee/activate")) {
        return new Response(
          JSON.stringify({
            access_token: "emp-jwt-2",
            refresh_token: "emp-ref-2",
            token_type: "bearer",
            expires_in: 900,
            user: {
              id: "emp-2",
              email: "new.hire@warp.test",
              full_name: "New Hire",
              role: "employee",
              is_active: true,
              created_at: "2026-12-02T00:00:00Z",
            },
          }),
          { status: 200 },
        );
      }
      if (url.includes("/api/chat/conversations?")) {
        return new Response(
          JSON.stringify({
            items: activeMessages.length
              ? [{ id: "conv-1", title: "PTO Question", message_count: 2, created_at: "2026-12-02T00:00:00Z", updated_at: "2026-12-02T00:00:00Z" }]
              : [],
            total: activeMessages.length ? 1 : 0,
          }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/chat/ask")) {
        activeMessages = [
          {
            id: "m-user-1",
            role: "user",
            content: "How many annual PTO days do employees get?",
            citations: [],
            created_at: "2026-12-02T00:00:00Z",
          },
          {
            id: "m-asst-1",
            role: "assistant",
            content: "Full-time employees accrue 18 PTO days per calendar year.",
            provider: "gemini",
            model_name: "gemini-3.5-flash-lite",
            latency_ms: 420,
            citations: [
              {
                id: "cit-1",
                document_id: "doc-1",
                document_title: "Leave Policy 2025",
                chunk_id: "chunk-123456",
                original_filename: "leave_policy.pdf",
                page_number: 2,
                supporting_excerpt: "Employees accrue 18 PTO days annually.",
                source_relevance_score: 0.91,
              },
            ],
            feedback: null,
            created_at: "2026-12-02T00:00:01Z",
          },
        ];
        return new Response(
          JSON.stringify({
            conversation_id: "conv-1",
            conversation_title: "PTO Question",
            user_message_id: "m-user-1",
            assistant_message_id: "m-asst-1",
            answer: "Full-time employees accrue 18 PTO days per calendar year.",
            grounded: true,
            citations: activeMessages[1].citations,
            provider: "gemini",
            model_name: "gemini-3.5-flash-lite",
            latency_ms: 420,
            input_tokens: 150,
            output_tokens: 14,
            context_truncated: false,
            created_at: "2026-12-02T00:00:01Z",
          }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/chat/conversations/conv-1")) {
        return new Response(
          JSON.stringify({
            id: "conv-1",
            title: "PTO Question",
            created_at: "2026-12-02T00:00:00Z",
            updated_at: "2026-12-02T00:00:01Z",
            messages: activeMessages,
          }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/chat/messages/m-asst-1/feedback")) {
        activeMessages[1].feedback = {
          id: "fb-1",
          message_id: "m-asst-1",
          employee_id: "emp-2",
          rating: "helpful",
          reason: "Accurate",
          created_at: "2026-12-02T00:00:02Z",
          updated_at: "2026-12-02T00:00:02Z",
        };
        return new Response(JSON.stringify(activeMessages[1].feedback), { status: 201 });
      }
      return new Response(null, { status: 404 });
    });

    renderAppAt(["/login/employee"]);
    await waitFor(() => expect(screen.getByLabelText(/Work email address/i)).toBeInTheDocument());
    const empBackLink = screen.getByRole("link", { name: /← Back to Home/i });
    expect(empBackLink).toHaveAttribute("href", "/");
    expect(document.querySelector("header")?.textContent).not.toContain("← Back to Home");
    expect(document.querySelector("header")?.nextElementSibling?.textContent).toContain("← Back to Home");

    // Step 1: unapproved email blocked
    await user.type(screen.getByLabelText(/Work email address/i), "denied@warp.test");
    await user.click(screen.getByRole("button", { name: /Continue/i }));
    await waitFor(() => expect(screen.getByText(/Access Not Approved/i)).toBeInTheDocument());

    // Retry with approved pending email -> Step 3 activation
    await user.click(screen.getByRole("button", { name: /Try a different email/i }));
    await user.type(screen.getByLabelText(/Work email address/i), "new.hire@warp.test");
    await user.click(screen.getByRole("button", { name: /Continue/i }));

    await waitFor(() =>
      expect(screen.getByRole("heading", { name: /Activate Employee Account/i })).toBeInTheDocument(),
    );
    expect(
      screen.getByText(
        "Note: Password must contain at least one letter and one number, with a minimum length of 10 characters.",
      ),
    ).toBeInTheDocument();
    await user.type(screen.getByLabelText(/One-time activation code/i), "WD-7K9M-P4X2");
    await user.type(screen.getByLabelText(/Full name/i), "New Hire");
    await user.type(screen.getByLabelText(/New password/i), "StrongEmployee123");
    await user.type(screen.getByLabelText(/Confirm password/i), "StrongEmployee123");
    await user.click(screen.getByRole("button", { name: /Activate & Enter Dashboard/i }));

    await waitFor(() =>
      expect(screen.getByText(/Ask about approved company documents/i)).toBeInTheDocument(),
    );

    // Ask question -> grounded answer + citation button + source inspector modal + feedback
    await user.type(screen.getByLabelText(/Ask a question/i), "How many annual PTO days?");
    await user.click(screen.getByRole("button", { name: /Send/i }));

    await waitFor(() =>
      expect(screen.getByText(/Full-time employees accrue 18 PTO days per calendar year/i)).toBeInTheDocument(),
    );
    // Clean answer layout: badges removed, latency and date/time kept
    expect(screen.queryByText(/Grounded Answer/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Insufficient Evidence/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/gemini \/ gemini-3\.5-flash-lite/i)).not.toBeInTheDocument();
    expect(screen.getByText(/420 ms/i)).toBeInTheDocument();

    // Repositioned account info (top-right header) & Grounded company Q&A (bottom-left sidebar)
    const banner = document.querySelector("header");
    const sidebar = document.querySelector("aside");
    expect(banner?.textContent).toContain("New Hire");
    expect(banner?.textContent).toContain("new.hire@warp.test");
    expect(banner?.textContent).not.toContain("Grounded company Q&A");
    expect(sidebar?.textContent).toContain("Grounded company Q&A");
    expect(sidebar?.textContent).not.toContain("new.hire@warp.test");

    await user.click(screen.getByText("Leave Policy 2025"));
    await waitFor(() =>
      expect(screen.getByText(/Employees accrue 18 PTO days annually/i)).toBeInTheDocument(),
    );
    await user.click(screen.getByRole("button", { name: /Close dialog/i }));

    // Submit helpful feedback
    await user.click(screen.getByRole("button", { name: /Thumbs up/i }));
    await user.type(screen.getByLabelText(/Feedback reason/i), "Accurate");
    await user.click(screen.getByRole("button", { name: /Submit feedback/i }));
    await waitFor(() => expect(screen.getByText(/Feedback: helpful/i)).toBeInTheDocument());
  });

  it("tests Admin Employee approval code reveal, Document validation, Analytics, Settings, and error translation", async () => {
    const user = userEvent.setup({ applyAccept: false });
    let logoutCalled = false;
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/api/auth/logout")) {
        logoutCalled = true;
        return new Response(JSON.stringify({ logged_out: true }), { status: 200 });
      }
      if (url.endsWith("/api/auth/refresh")) {
        return new Response(
          JSON.stringify({ access_token: "adm-jwt", refresh_token: "r", token_type: "bearer", expires_in: 900 }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/auth/me")) {
        return new Response(
          JSON.stringify({
            id: "adm-1",
            email: "admin@warp.test",
            full_name: "Alice Admin",
            role: "admin",
            is_active: true,
            created_at: "2026-12-02T00:00:00Z",
          }),
          { status: 200 },
        );
      }
      if (
        url.includes("/api/admin/employees/invitations") ||
        url.includes("/api/admin/employees/approve")
      ) {
        return new Response(
          JSON.stringify({
            employee: {
              id: "inv:1",
              user_id: null,
              invitation_id: "inv-1",
              email: "sam@warp.test",
              full_name: null,
              status: "pending_activation",
              is_active: false,
              has_activation_code: true,
              expires_at: "2026-12-05T00:00:00Z",
              created_at: "2026-12-02T00:00:00Z",
              last_login_at: null,
            },
            activation_code: "WD-9X4L-Q2M8",
            expires_at: "2026-12-05T00:00:00Z",
            notice: "Copy now; stored hashed only.",
          }),
          { status: 201 },
        );
      }
      if (url.includes("/api/admin/employees")) {
        return new Response(JSON.stringify({ items: [], total: 0 }), { status: 200 });
      }
      if (url.includes("/api/admin/documents")) {
        return new Response(JSON.stringify({ items: [], total: 0 }), { status: 200 });
      }
      if (url.includes("/api/admin/analytics")) {
        return new Response(
          JSON.stringify({
            questions_per_day: [{ date: "2026-12-02", questions: 5, avg_latency_ms: 410 }],
            feedback_summary: { helpful: 4, unhelpful: 1, total: 5 },
            employee_summary: { active: 3, suspended: 0, pending_activation: 1 },
            document_summary: { indexed: 2, failed: 0, processing: 0, uploaded: 0, deleted: 0, by_file_type: { pdf: 2 } },
            provider_usage: [
              {
                provider: "gemini",
                model_name: "gemini-3.5-flash-lite",
                requests: 5,
                success_count: 4,
                no_evidence_count: 1,
                error_count: 0,
                avg_latency_ms: 410,
                total_input_tokens: 900,
                total_output_tokens: 120,
              },
            ],
          }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/auth/admin/mfa/status")) {
        return new Response(
          JSON.stringify({ mfa_enabled: false, enrolled_at: null, recovery_codes_remaining: 0 }),
          { status: 200 },
        );
      }
      if (url.includes("/api/admin/settings")) {
        return new Response(
          JSON.stringify({
            llm_provider: "gemini",
            gemini_model: "gemini-3.5-flash-lite",
            gemini_configured: true,
            llm_ready: true,
            embedding_provider: "deterministic",
            embedding_model: "blake2b-ngram-hash-768",
            embedding_dimension: 768,
            document_storage_provider: "local",
            r2_configured: false,
            max_upload_file_bytes: 15728640,
            chunk_size: 500,
            chunk_overlap: 100,
            rag_top_k: 5,
            rag_min_similarity: 0.15,
            rag_max_context_chars: 3000,
            max_output_tokens: 512,
            gemini_timeout_seconds: 20,
            chat_max_question_chars: 2000,
            chat_rate_limit_max_requests: 20,
            chat_rate_limit_window_seconds: 60,
            tinylm_loaded: true,
          }),
          { status: 200 },
        );
      }
      return new Response(null, { status: 404 });
    });

    renderAppAt(["/admin/employees"]);
    await waitFor(() => expect(screen.getByLabelText(/Employee work email/i)).toBeInTheDocument());

    await user.type(screen.getByLabelText(/Employee work email/i), "sam@warp.test");
    await user.click(screen.getByRole("button", { name: /Generate Invitation/i }));
    await waitFor(() => expect(screen.getByText("WD-9X4L-Q2M8")).toBeInTheDocument());
    await user.click(screen.getByRole("button", { name: /Close dialog/i }));

    // Navigate to Documents and test invalid extension error banner
    await user.click(screen.getByRole("link", { name: /^Documents$/i }));
    await waitFor(() => expect(screen.getByLabelText(/File \(PDF, DOCX, TXT/i)).toBeInTheDocument());
    const badFile = new File(["binary"], "malware.exe", { type: "application/octet-stream" });
    await user.upload(screen.getByLabelText(/File \(PDF, DOCX, TXT/i), badFile);
    expect(screen.getByText(/Unsupported file extension/i)).toBeInTheDocument();

    // Navigate to Analytics & Settings
    await user.click(screen.getByRole("link", { name: /^Analytics$/i }));
    await waitFor(() => expect(screen.getByText(/Provider Usage Breakdown/i)).toBeInTheDocument(), { timeout: 5000 });
    expect(screen.getByText("gemini-3.5-flash-lite")).toBeInTheDocument();

    await user.click(screen.getByRole("link", { name: /^Settings$/i }));
    await waitFor(() => expect(screen.getByText(/Key Configured/i)).toBeInTheDocument());

    // Admin Sign Out is positioned in top-right header (not duplicated in sidebar)
    const adminHeader = document.querySelector("header");
    const adminSidebar = document.querySelector("aside");
    expect(adminHeader?.textContent).toContain("Administrator Console");
    expect(adminHeader?.textContent).toContain("Alice Admin");
    expect(adminHeader?.textContent).toContain("admin@warp.test");
    expect(adminHeader?.textContent).toContain("Sign out");
    expect(adminSidebar?.textContent).toContain("WarpDrive Assistant");
    expect(adminSidebar?.textContent).not.toContain("Sign out");
    expect(adminSidebar?.textContent).not.toContain("admin@warp.test");
    expect(screen.getAllByRole("button", { name: /^Sign out$/i })).toHaveLength(1);

    // Clicking Sign out triggers existing authService.logout -> redirects to Admin Login
    await user.click(screen.getByRole("button", { name: /^Sign out$/i }));
    await waitFor(() => {
      expect(logoutCalled).toBe(true);
      expect(screen.getByRole("heading", { name: /Administrator Login/i })).toBeInTheDocument();
    });

    // Error translation helper checks
    expect(getFriendlyErrorMessage(new ApiError("timeout", 504))).toMatch(/timed out/i);
    expect(getFriendlyErrorMessage(new ApiError("quota", 429, "rate_limited", 15))).toMatch(/15s/);
    expect(getFriendlyErrorMessage(new ApiError("down", 0))).toMatch(/cold sleep/i);
  });

  it("shows completed task status separately from the temporary memory category", async () => {
    const user = userEvent.setup();
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/api/auth/refresh")) {
        return new Response(
          JSON.stringify({ access_token: "emp-jwt", refresh_token: "r", token_type: "bearer", expires_in: 900 }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/auth/me")) {
        return new Response(
          JSON.stringify({
            id: "u-emp",
            email: "emp@warp.test",
            full_name: "Bob Employee",
            role: "employee",
            is_active: true,
            created_at: "2026-12-02T00:00:00Z",
          }),
          { status: 200 },
        );
      }
      if (url.includes("/api/chat/conversations?")) {
        return new Response(JSON.stringify({ items: [], total: 0 }), { status: 200 });
      }
      if (url.includes("/api/memories?")) {
        return new Response(
          JSON.stringify({
            memories: [
              {
                id: "task-completed-1",
                category: "temporary",
                content: "Complete the employee dashboard and finish its API integration.",
                memory_type: "task",
                status: "completed",
                recorded_date: "2026-12-23",
                event_at: "2026-12-25T12:00:00Z",
                expires_at: "2027-01-22T05:29:20Z",
                created_at: "2026-12-23T05:29:20Z",
                updated_at: "2026-12-23T09:15:07Z",
              },
              {
                id: "plan-active-1",
                category: "temporary",
                content: "Take leave on Monday 28 December 2026",
                memory_type: "plan",
                status: "active",
                recorded_date: "2026-12-23",
                event_at: "2026-12-28T12:00:00Z",
                expires_at: "2027-01-22T06:16:55Z",
                created_at: "2026-12-23T06:16:55Z",
                updated_at: "2026-12-23T06:16:55Z",
              },
            ],
            total: 2,
          }),
          { status: 200 },
        );
      }
      return new Response(null, { status: 404 });
    });

    renderAppAt(["/employee/chat"]);
    await user.click(await screen.findByRole("button", { name: /My Memory/i }));

    await waitFor(() => expect(screen.getByText("Completed")).toBeInTheDocument());
    expect(screen.getAllByText("Temporary")).toHaveLength(2);
    expect(screen.getByText("Complete the employee dashboard and finish its API integration.")).toHaveClass(
      "line-through",
    );
    expect(screen.getByText("Active")).toBeInTheDocument();
    expect(screen.getByText("Take leave on Monday 28 December 2026")).toBeInTheDocument();
  });

  it("supports responsive navigation drawers and employee conversation soft-delete modal", async () => {
    const user = userEvent.setup();
    let conversations = [
      {
        id: "c-hist-1",
        title: "Hybrid Policy Q",
        message_count: 2,
        created_at: "2026-12-02T00:00:00Z",
        updated_at: "2026-12-02T00:00:00Z",
      },
    ];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.endsWith("/api/auth/refresh")) {
        return new Response(
          JSON.stringify({ access_token: "emp-jwt", refresh_token: "r", token_type: "bearer", expires_in: 900 }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/auth/me")) {
        return new Response(
          JSON.stringify({
            id: "u-emp",
            email: "emp@warp.test",
            full_name: "Bob Employee",
            role: "employee",
            is_active: true,
            created_at: "2026-12-02T00:00:00Z",
          }),
          { status: 200 },
        );
      }
      if (url.includes("/api/chat/conversations?")) {
        return new Response(
          JSON.stringify({ items: conversations, total: conversations.length }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/chat/conversations/c-hist-1") && init?.method === "DELETE") {
        conversations = [];
        return new Response(
          JSON.stringify({
            deleted: true,
            id: "c-hist-1",
            deleted_at: "2026-12-02T01:00:00Z",
            retained_for_admin_audit: true,
            detail: "Removed from view.",
          }),
          { status: 200 },
        );
      }
      return new Response(null, { status: 404 });
    });

    renderAppAt(["/employee/chat"]);
    await waitFor(() => expect(screen.getByText("Hybrid Policy Q")).toBeInTheDocument());

    // Mobile drawer opens & closes cleanly
    await user.click(screen.getByRole("button", { name: /Open conversations menu/i }));
    expect(screen.getByRole("button", { name: /Close sidebar/i })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Close sidebar/i }));

    // Soft-delete modal opens with administrative retention disclosure and removes from history
    await user.click(screen.getByRole("button", { name: /Delete Hybrid Policy Q/i }));
    expect(screen.getByText(/Administrative Audit Notice/i)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Remove from view/i }));
    await waitFor(() => expect(screen.queryByText("Hybrid Policy Q")).not.toBeInTheDocument());
  });

  it("renders Markdown assistant responses cleanly with lists, spacing, copy, citations, and XSS safety", async () => {
    const user = userEvent.setup();
    const richAnswer = [
      "**28 days of standard paid leave per calendar year**",
      "",
      "## Standard annual breakdown",
      "",
      "Full-time employees receive **28 days** overall, with \\*pro-rated\\* monthly accrual and \\*\\*no hidden fees\\*\\*:",
      "",
      "- **18 days** of Annual Paid Time Off (PTO)",
      "- **10 days** of *paid* sick leave",
      "",
      "### Additional leave steps",
      "",
      "1. Submit parental leave notices via HR portal.",
      "2. Report urgent bereavement needs to your manager.",
      "",
      "Also visit [Official Handbook](https://warpdrive.example/handbook) and ignore [xss](javascript:alert(1)).",
      "",
      "<script>alert(1)</script><img src=x onerror=alert(1)>",
    ].join("\n");

    const { container } = render(<MarkdownMessage content={richAnswer} />);
    const root = container.firstElementChild as HTMLElement;
    expect(root.className).toContain("space-y-3");

    // Prominent bold conclusion, bold/italic spans, headings, bullet & numbered lists
    const strongTexts = Array.from(container.querySelectorAll("strong")).map((el) => el.textContent);
    expect(strongTexts).toContain("28 days of standard paid leave per calendar year");
    expect(strongTexts).toContain("18 days");
    expect(strongTexts).toContain("no hidden fees");

    const emTexts = Array.from(container.querySelectorAll("em")).map((el) => el.textContent);
    expect(emTexts).toContain("pro-rated");
    expect(emTexts).toContain("paid");

    expect(container.querySelectorAll("ul li")).toHaveLength(2);
    expect(container.querySelectorAll("ol li")).toHaveLength(2);
    expect(container.querySelector("h3")?.textContent).toBe("Standard annual breakdown");
    expect(container.querySelector("h4")?.textContent).toBe("Additional leave steps");
    expect(container.querySelectorAll("p").length).toBeGreaterThanOrEqual(3);

    // Zero raw markdown markers (**, \*\*, \*) and zero XSS execution
    const renderedText = container.textContent ?? "";
    expect(renderedText).not.toContain("**");
    expect(renderedText).not.toContain("\\*");
    expect(container.querySelectorAll("script, img")).toHaveLength(0);

    const anchors = Array.from(container.querySelectorAll("a"));
    expect(anchors).toHaveLength(1);
    expect(anchors[0]).toHaveAttribute("href", "https://warpdrive.example/handbook");
    expect(anchors[0]).toHaveAttribute("rel", "noopener noreferrer");

    cleanup();

    // End-to-end inside EmployeeChatPage: renders Markdown answer + Copy + clickable citation + feedback
    const writeTextSpy = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText: writeTextSpy },
      configurable: true,
    });

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/api/auth/refresh")) {
        return new Response(
          JSON.stringify({ access_token: "emp-jwt", refresh_token: "r", token_type: "bearer", expires_in: 900 }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/auth/me")) {
        return new Response(
          JSON.stringify({
            id: "u-emp",
            email: "emp@warp.test",
            full_name: "Bob Employee",
            role: "employee",
            is_active: true,
            created_at: "2026-12-02T00:00:00Z",
          }),
          { status: 200 },
        );
      }
      if (url.includes("/api/chat/conversations?")) {
        return new Response(
          JSON.stringify({
            items: [
              {
                id: "c-md-1",
                title: "Stolen laptop question",
                message_count: 2,
                created_at: "2026-12-02T00:00:00Z",
                updated_at: "2026-12-02T00:00:00Z",
              },
            ],
            total: 1,
          }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/chat/conversations/c-md-1")) {
        return new Response(
          JSON.stringify({
            id: "c-md-1",
            title: "Stolen laptop question",
            created_at: "2026-12-02T00:00:00Z",
            updated_at: "2026-12-02T00:00:01Z",
            messages: [
              {
                id: "m-u-1",
                role: "user",
                content: "What should I do if my company laptop is stolen?",
                citations: [],
                created_at: "2026-12-02T00:00:00Z",
              },
              {
                id: "m-a-1",
                role: "assistant",
                content:
                  "**Within 60 minutes**\n\nIf your company laptop is stolen, report it to the InfoSec Hotline within **60 minutes**.\n\n- Trigger remote wipe\n- Change SSO password",
                provider: "gemini",
                model_name: "gemini-3.5-flash-lite",
                latency_ms: 310,
                citations: [
                  {
                    id: "cit-sec-1",
                    document_id: "doc-sec-1",
                    document_title: "IT Security Procedure",
                    chunk_id: "chunk-sec-1",
                    original_filename: "it_security.pdf",
                    page_number: 1,
                    supporting_excerpt: "Report within 60 minutes for immediate remote wipe.",
                    source_relevance_score: 0.94,
                  },
                ],
                feedback: null,
                created_at: "2026-12-02T00:00:01Z",
              },
            ],
          }),
          { status: 200 },
        );
      }
      return new Response(null, { status: 404 });
    });

    renderAppAt(["/employee/chat"]);
    await waitFor(() => expect(screen.getByText("Stolen laptop question")).toBeInTheDocument());
    await user.click(screen.getByText("Stolen laptop question"));

    await waitFor(() => expect(screen.getByText("Within 60 minutes")).toBeInTheDocument());
    expect(document.querySelector("ul li")).toBeInTheDocument();
    expect(screen.getByText("IT Security Procedure")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /^Copy$/i }));
    expect(writeTextSpy).toHaveBeenCalledWith(
      expect.stringContaining("**Within 60 minutes**"),
    );

    await user.click(screen.getByText("IT Security Procedure"));
    await waitFor(() =>
      expect(screen.getByText(/Report within 60 minutes for immediate remote wipe/i)).toBeInTheDocument(),
    );
  });

  it("supports original PDF/DOCX/TXT preview, download, extracted text, missing-file notice, and employee invitation statuses", async () => {
    const user = userEvent.setup();
    const origCreateObjectUrl = URL.createObjectURL;
    const origRevokeObjectUrl = URL.revokeObjectURL;
    URL.createObjectURL = vi.fn(() => "blob:mock-object-url");
    URL.revokeObjectURL = vi.fn();
    let downloadCalled = false;

    const docs = [
      {
        id: "doc-pdf",
        title: "Leave PDF",
        original_filename: "Leave Policy.pdf",
        file_type: "pdf",
        file_size: 2048,
        checksum: "a".repeat(64),
        status: "indexed",
        chunk_count: 2,
        uploaded_by: "adm-1",
        created_at: "2026-12-03T00:00:00Z",
        updated_at: "2026-12-03T00:00:00Z",
        indexed_at: "2026-12-03T00:00:00Z",
        error_message: null,
      },
      {
        id: "doc-docx",
        title: "Handbook DOCX",
        original_filename: "handbook.docx",
        file_type: "docx",
        file_size: 4096,
        checksum: "b".repeat(64),
        status: "indexed",
        chunk_count: 1,
        uploaded_by: "adm-1",
        created_at: "2026-12-03T00:00:00Z",
        updated_at: "2026-12-03T00:00:00Z",
        indexed_at: "2026-12-03T00:00:00Z",
        error_message: null,
      },
      {
        id: "doc-txt",
        title: "Missing TXT",
        original_filename: "notes.txt",
        file_type: "txt",
        file_size: 512,
        checksum: "c".repeat(64),
        status: "indexed",
        chunk_count: 1,
        uploaded_by: "adm-1",
        created_at: "2026-12-03T00:00:00Z",
        updated_at: "2026-12-03T00:00:00Z",
        indexed_at: "2026-12-03T00:00:00Z",
        error_message: null,
      },
    ];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/api/auth/refresh")) {
        return new Response(
          JSON.stringify({ access_token: "adm-jwt", refresh_token: "r", token_type: "bearer", expires_in: 900 }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/auth/me")) {
        return new Response(
          JSON.stringify({
            id: "adm-1",
            email: "admin@warp.test",
            full_name: "Alice Admin",
            role: "admin",
            is_active: true,
            created_at: "2026-12-02T00:00:00Z",
          }),
          { status: 200 },
        );
      }
      if (url.includes("/api/admin/documents?")) {
        return new Response(JSON.stringify({ items: docs, total: docs.length }), { status: 200 });
      }
      if (url.endsWith("/api/admin/documents/doc-pdf/preview")) {
        return new Response(
          JSON.stringify({
            id: "doc-pdf",
            title: "Leave PDF",
            original_filename: "Leave Policy.pdf",
            file_type: "pdf",
            file_size: 2048,
            content_type: "application/pdf",
            page_count: 3,
            raw_text: null,
            docx_blocks: null,
          }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/admin/documents/doc-pdf/original")) {
        return new Response("%PDF-1.4\n", {
          status: 200,
          headers: { "Content-Type": "application/pdf" },
        });
      }
      if (url.endsWith("/api/admin/documents/doc-pdf/download")) {
        downloadCalled = true;
        return new Response("%PDF-1.4\n", {
          status: 200,
          headers: { "Content-Type": "application/pdf" },
        });
      }
      if (url.endsWith("/api/admin/documents/doc-docx/preview")) {
        return new Response(
          JSON.stringify({
            id: "doc-docx",
            title: "Handbook DOCX",
            original_filename: "handbook.docx",
            file_type: "docx",
            file_size: 4096,
            content_type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            page_count: null,
            raw_text: null,
            docx_blocks: [
              { kind: "heading", level: 1, ordered: null, runs: [{ text: "Handbook Heading", bold: true, italic: false, underline: false }], rows: [] },
              { kind: "list_item", level: null, ordered: false, runs: [{ text: "Carry badge", bold: false, italic: true, underline: false }], rows: [] },
              { kind: "table", level: null, ordered: null, runs: [], rows: [["Rule", "Cap"], ["Meals", "$45"]] },
            ],
          }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/admin/documents/doc-txt/preview")) {
        return new Response(
          JSON.stringify({ detail: "Original uploaded document file is unavailable in storage for this record." }),
          { status: 404 },
        );
      }
      if (url.endsWith("/api/admin/documents/doc-pdf/extracted-text")) {
        return new Response(
          JSON.stringify({
            id: "doc-pdf",
            title: "Leave PDF",
            original_filename: "Leave Policy.pdf",
            file_type: "pdf",
            status: "indexed",
            total_chunks: 1,
            chunks: [
              {
                id: "ch-1",
                chunk_index: 0,
                page_number: 1,
                section_heading: "1. PTO",
                token_count: 18,
                content: "Employees accrue 18 PTO days annually.",
              },
            ],
          }),
          { status: 200 },
        );
      }
      if (url.includes("/api/admin/employees/invitations/inv-exp/regenerate")) {
        return new Response(
          JSON.stringify({
            employee: {
              id: "inv:exp",
              user_id: null,
              invitation_id: "inv-new",
              email: "expired@warp.test",
              full_name: null,
              status: "pending_activation",
              is_active: false,
              has_activation_code: true,
              expires_at: "2026-12-07T00:00:00Z",
              created_at: "2026-12-04T00:00:00Z",
              last_login_at: null,
            },
            activation_code: "WD-NEW7-CODE",
            expires_at: "2026-12-07T00:00:00Z",
            notice: "Copy now; stored hashed only.",
          }),
          { status: 201 },
        );
      }
      if (url.includes("/api/admin/employees?")) {
        return new Response(
          JSON.stringify({
            items: [
              {
                id: "user:1",
                user_id: "u-1",
                invitation_id: null,
                email: "active@warp.test",
                full_name: "Active Emp",
                status: "active",
                is_active: true,
                has_activation_code: false,
                expires_at: null,
                created_at: "2026-12-01T00:00:00Z",
                last_login_at: "2026-12-02T00:00:00Z",
              },
              {
                id: "inv:exp",
                user_id: null,
                invitation_id: "inv-exp",
                email: "expired@warp.test",
                full_name: null,
                status: "expired",
                is_active: false,
                has_activation_code: true,
                expires_at: "2026-12-02T00:00:00Z",
                created_at: "2026-11-30T00:00:00Z",
                last_login_at: null,
              },
              {
                id: "inv:lock",
                user_id: null,
                invitation_id: "inv-lock",
                email: "locked@warp.test",
                full_name: null,
                status: "locked",
                is_active: false,
                has_activation_code: true,
                expires_at: "2026-12-05T00:00:00Z",
                created_at: "2026-12-01T00:00:00Z",
                last_login_at: null,
              },
            ],
            total: 3,
          }),
          { status: 200 },
        );
      }
      return new Response(null, { status: 404 });
    });

    try {
      renderAppAt(["/admin/documents"]);
      await waitFor(() => expect(screen.getByText("Leave PDF")).toBeInTheDocument());

      // PDF original preview
      await user.click(screen.getByRole("button", { name: /Preview Original Leave PDF/i }));
      await waitFor(() =>
        expect(screen.getByTitle("Original PDF preview: Leave Policy.pdf")).toBeInTheDocument(),
      );
      await user.click(screen.getByRole("button", { name: /Close dialog/i }));

      // Download original PDF
      await user.click(screen.getByRole("button", { name: /Download Original Leave PDF/i }));
      await waitFor(() => expect(downloadCalled).toBe(true));

      // DOCX original preview preserves headings, lists, and tables
      await user.click(screen.getByRole("button", { name: /Preview Original Handbook DOCX/i }));
      await waitFor(() => expect(screen.getByText("Handbook Heading")).toBeInTheDocument());
      expect(screen.getByText("Carry badge")).toBeInTheDocument();
      expect(screen.getByText("$45")).toBeInTheDocument();
      await user.click(screen.getByRole("button", { name: /Close dialog/i }));

      // Missing original binary reports clearly
      await user.click(screen.getByRole("button", { name: /Preview Original Missing TXT/i }));
      await waitFor(() => expect(screen.getByText(/Original file unavailable/i)).toBeInTheDocument());
      expect(
        screen.getByText(/Original uploaded document file is unavailable in storage/i),
      ).toBeInTheDocument();
      await user.click(screen.getByRole("button", { name: /Close dialog/i }));

      // Extracted chunks view works separately
      await user.click(screen.getByRole("button", { name: /View Extracted Text Leave PDF/i }));
      await waitFor(() => expect(screen.getByText(/Employees accrue 18 PTO days annually/i)).toBeInTheDocument());
      await user.click(screen.getByRole("button", { name: /Close dialog/i }));

      // Navigate to Employees and verify Activated/Expired/Locked badges + Regenerate action
      await user.click(screen.getByRole("link", { name: /^Employees$/i }));
      await waitFor(() => expect(screen.getByText("expired@warp.test")).toBeInTheDocument());
      expect(screen.getAllByText("Activated").length).toBeGreaterThan(0);
      expect(screen.getAllByText("Expired").length).toBeGreaterThan(0);
      expect(screen.getAllByText("Locked").length).toBeGreaterThan(0);

      await user.click(screen.getAllByRole("button", { name: /^Regenerate$/i })[0]);
      await waitFor(() => expect(screen.getByText("WD-NEW7-CODE")).toBeInTheDocument());
    } finally {
      URL.createObjectURL = origCreateObjectUrl;
      URL.revokeObjectURL = origRevokeObjectUrl;
    }
  });

  it("clears private query data on logout and session expiry", async () => {
    const user = userEvent.setup();
    let refreshCalls = 0;
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/api/auth/refresh")) {
        refreshCalls += 1;
        if (refreshCalls === 1) {
          return new Response(
            JSON.stringify({ access_token: "employee-test-jwt", token_type: "bearer", expires_in: 900 }),
            { status: 200 },
          );
        }
        return new Response(null, { status: 401 });
      }
      if (url.endsWith("/api/auth/me")) {
        return new Response(
          JSON.stringify({
            id: "employee-cache-test",
            email: "cache-test@warp.test",
            full_name: "Cache Test Employee",
            role: "employee",
            is_active: true,
            created_at: "2026-12-02T00:00:00Z",
          }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/security-cache-test")) return new Response(null, { status: 401 });
      if (url.endsWith("/api/auth/logout")) {
        return new Response(JSON.stringify({ logged_out: true }), { status: 200 });
      }
      return new Response(null, { status: 404 });
    });

    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    queryClient.setQueryData(["employee-private-data"], { employee_name: "Cache Test Employee" });
    render(
      <QueryClientProvider client={queryClient}>
        <AuthProvider>
          <SecuritySessionActions />
        </AuthProvider>
      </QueryClientProvider>,
    );

    await screen.findByText("Authenticated test employee");
    await user.click(screen.getByRole("button", { name: /Trigger expired request/i }));
    await waitFor(() => expect(screen.getByText("Signed out")).toBeInTheDocument());
    expect(queryClient.getQueryData(["employee-private-data"])).toBeUndefined();

    queryClient.setQueryData(["employee-private-data"], { employee_name: "Stale employee data" });
    await user.click(screen.getByRole("button", { name: /Sign out test session/i }));
    await waitFor(() => expect(queryClient.getQueryData(["employee-private-data"])).toBeUndefined());
  });

  it("handles memory API 503 disabled response gracefully without retries while keeping normal chat functional", async () => {
    const user = userEvent.setup();
    let memoryFetchCount = 0;

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/api/auth/refresh")) {
        return new Response(
          JSON.stringify({ access_token: "emp-jwt", token_type: "bearer", expires_in: 900 }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/auth/me")) {
        return new Response(
          JSON.stringify({
            id: "u-emp-503",
            email: "emp503@warp.test",
            full_name: "Maya Employee",
            role: "employee",
            is_active: true,
            created_at: "2026-12-02T00:00:00Z",
          }),
          { status: 200 },
        );
      }
      if (url.includes("/api/chat/conversations?")) {
        return new Response(JSON.stringify({ items: [], total: 0 }), { status: 200 });
      }
      if (url.includes("/api/memories")) {
        memoryFetchCount += 1;
        return new Response(
          JSON.stringify({
            detail: "Employee memory feature is temporarily disabled.",
            error_code: "service_unavailable",
          }),
          { status: 503 },
        );
      }
      if (url.endsWith("/api/chat/ask")) {
        return new Response(
          JSON.stringify({
            conversation_id: "c-normal-1",
            conversation_title: "Leave Notice",
            user_message_id: "m-u-1",
            assistant_message_id: "m-a-1",
            answer: "Planned leave requires **2 working days** advance notice.",
            grounded: true,
            citations: [
              {
                id: "cit-1",
                document_id: "d-1",
                document_title: "Leave Policy",
                original_filename: "leave_policy.pdf",
                chunk_id: "chk-1",
                page_number: 1,
                snippet: "Planned leave requires 2 working days advance notice.",
                relevance_score: 0.91,
              },
            ],
            provider: "gemini",
            model_name: "gemini-3.5-flash-lite",
            latency_ms: 145,
            created_at: "2026-12-28T05:00:00Z",
          }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/chat/conversations/c-normal-1")) {
        return new Response(
          JSON.stringify({
            id: "c-normal-1",
            title: "Leave Notice",
            messages: [
              { id: "m-u-1", role: "user", content: "What notice is required for leave?", citations: [], created_at: "2026-12-28T05:00:00Z" },
              {
                id: "m-a-1",
                role: "assistant",
                content: "Planned leave requires **2 working days** advance notice.",
                grounded: true,
                citations: [
                  {
                    id: "cit-1",
                    document_id: "d-1",
                    document_title: "Leave Policy",
                    original_filename: "leave_policy.pdf",
                    chunk_id: "chk-1",
                    page_number: 1,
                    snippet: "Planned leave requires 2 working days advance notice.",
                    relevance_score: 0.91,
                  },
                ],
                created_at: "2026-12-28T05:00:01Z",
              },
            ],
          }),
          { status: 200 },
        );
      }
      return new Response(null, { status: 404 });
    });

    renderAppAt(["/employee/chat"]);
    await user.click(await screen.findByRole("button", { name: /My Memory/i }));

    await waitFor(() =>
      expect(screen.getByText("Employee memory is temporarily disabled")).toBeInTheDocument(),
    );
    expect(memoryFetchCount).toBe(1);
    expect(screen.queryByLabelText(/Save a permanent memory/i)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Save memory$/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Retry$/i })).not.toBeInTheDocument();
    expect(screen.queryByText(/memory database may be unavailable/i)).not.toBeInTheDocument();

    // Close and reopen My Memory -> no additional API calls once disabled
    await user.click(screen.getByRole("button", { name: /Close dialog/i }));
    await user.click(screen.getByRole("button", { name: /My Memory/i }));
    expect(screen.getByText("Employee memory is temporarily disabled")).toBeInTheDocument();
    expect(memoryFetchCount).toBe(1);
    await user.click(screen.getByRole("button", { name: /Close dialog/i }));

    // Normal chat & citations continue working without calling /api/memories
    await user.type(
      screen.getByPlaceholderText(/Ask a question about company policies/i),
      "What notice is required for leave?",
    );
    await user.click(screen.getByRole("button", { name: /Send/i }));
    await waitFor(() => expect(screen.getByText(/Leave Policy/i)).toBeInTheDocument());
    expect(memoryFetchCount).toBe(1);
  });

  it("allows manual retry on transient non-disabled memory 503 errors without auto-retry", async () => {
    const user = userEvent.setup();
    let memoryFetchCount = 0;

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/api/auth/refresh")) {
        return new Response(
          JSON.stringify({ access_token: "emp-jwt", token_type: "bearer", expires_in: 900 }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/auth/me")) {
        return new Response(
          JSON.stringify({
            id: "u-emp-transient",
            email: "transient@warp.test",
            full_name: "Maya Transient",
            role: "employee",
            is_active: true,
            created_at: "2026-12-02T00:00:00Z",
          }),
          { status: 200 },
        );
      }
      if (url.includes("/api/chat/conversations?")) {
        return new Response(JSON.stringify({ items: [], total: 0 }), { status: 200 });
      }
      if (url.includes("/api/memories")) {
        memoryFetchCount += 1;
        if (memoryFetchCount === 1) {
          return new Response(
            JSON.stringify({
              detail: "Personal memory database is currently unavailable.",
              error_code: "service_unavailable",
            }),
            { status: 503 },
          );
        }
        return new Response(JSON.stringify({ memories: [], total: 0 }), { status: 200 });
      }
      return new Response(null, { status: 404 });
    });

    renderAppAt(["/employee/chat"]);
    await user.click(await screen.findByRole("button", { name: /My Memory/i }));

    await waitFor(() =>
      expect(screen.getByText("Unable to load employee memories")).toBeInTheDocument(),
    );
    expect(memoryFetchCount).toBe(1);
    expect(screen.queryByLabelText(/Save a permanent memory/i)).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /^Retry$/i }));
    await waitFor(() => expect(screen.getByText("No memories saved yet")).toBeInTheDocument());
    expect(memoryFetchCount).toBe(2);
    expect(screen.getByLabelText(/Save a permanent memory/i)).toBeInTheDocument();
  });

  it("isolates React Query cache across account switch and failed logout", async () => {
    const user = userEvent.setup();
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/api/auth/refresh")) {
        return new Response(
          JSON.stringify({ access_token: "emp-a-jwt", token_type: "bearer", expires_in: 900 }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/auth/me")) {
        return new Response(
          JSON.stringify({
            id: "emp-a",
            email: "a@warp.test",
            full_name: "Employee A",
            role: "employee",
            is_active: true,
            created_at: "2026-12-02T00:00:00Z",
          }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/auth/logout")) {
        return new Response(null, { status: 500 });
      }
      return new Response(null, { status: 404 });
    });

    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    queryClient.setQueryData(["employee-conversations"], { items: [{ id: "conv-a" }], total: 1 });
    render(
      <QueryClientProvider client={queryClient}>
        <AuthProvider>
          <SecuritySessionActions />
        </AuthProvider>
      </QueryClientProvider>,
    );

    await screen.findByText("Authenticated test employee");
    await user.click(screen.getByRole("button", { name: /Sign out test session/i }));
    await waitFor(() => expect(screen.getByText("Signed out")).toBeInTheDocument());
    expect(queryClient.getQueryData(["employee-conversations"])).toBeUndefined();
  });

  it("supports two-step Admin MFA login challenge and Admin Settings enrollment + offboarding preview", async () => {
    const controlledInputWarnings: string[] = [];
    const originalConsoleError = console.error;
    vi.spyOn(console, "error").mockImplementation((...args: unknown[]) => {
      if (String(args[0]).includes("uncontrolled input to be controlled")) {
        controlledInputWarnings.push(args.map(String).join(" "));
      }
      originalConsoleError(...args);
    });

    const user = userEvent.setup();
    let mfaEnabled = false;
    let offboardDryRunSeen = false;
    let offboardConfirmed = false;

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const bodyObj = init?.body ? JSON.parse(String(init.body)) : {};
      if (url.endsWith("/api/auth/refresh")) {
        return new Response(null, { status: 401 });
      }
      if (url.endsWith("/api/auth/login")) {
        return new Response(
          JSON.stringify({
            access_token: null,
            token_type: null,
            expires_in: 0,
            user: null,
            mfa_required: true,
            mfa_challenge_token: "challenge-token-1234567890",
          }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/auth/mfa/verify")) {
        return new Response(
          JSON.stringify({
            access_token: "admin-mfa-jwt",
            token_type: "bearer",
            expires_in: 900,
            mfa_required: false,
            user: {
              id: "adm-1",
              email: "admin@warp.test",
              full_name: "Alice Admin",
              role: "admin",
              is_active: true,
              created_at: "2026-12-02T00:00:00Z",
            },
          }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/admin/overview")) {
        return new Response(
          JSON.stringify({
            total_employees: 1,
            active_employees: 1,
            suspended_employees: 0,
            pending_activation_employees: 0,
            total_documents: 1,
            indexed_documents: 1,
            failed_documents: 0,
            total_questions: 1,
            helpful_feedback_count: 1,
            unhelpful_feedback_count: 0,
            recent_activity: [],
          }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/auth/admin/mfa/status")) {
        return new Response(
          JSON.stringify({
            mfa_enabled: mfaEnabled,
            enrolled_at: mfaEnabled ? "2026-12-28T08:00:00Z" : null,
            recovery_codes_remaining: mfaEnabled ? 8 : 0,
          }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/auth/admin/mfa/setup")) {
        return new Response(
          JSON.stringify({
            secret: "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP",
            otpauth_uri: "otpauth://totp/WarpDrive%20Assistant:admin%40warp.test?secret=JBSWY3DPEHPK3PXP",
          }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/auth/admin/mfa/confirm")) {
        mfaEnabled = true;
        return new Response(
          JSON.stringify({
            mfa_enabled: true,
            recovery_codes: ["ABCD-EFGH", "IJKL-MNOP"],
            session_invalidated: true,
            access_token: "admin-mfa-rotated-jwt",
            token_type: "bearer",
            expires_in: 900,
            user: {
              id: "adm-1",
              email: "admin@warp.test",
              full_name: "Alice Admin",
              role: "admin",
              is_active: true,
              created_at: "2026-12-02T00:00:00Z",
            },
          }),
          { status: 200 },
        );
      }
      if (url.includes("/api/admin/settings")) {
        return new Response(
          JSON.stringify({
            llm_provider: "gemini",
            gemini_model: "gemini-3.5-flash-lite",
            gemini_configured: true,
            llm_ready: true,
            embedding_provider: "deterministic",
            embedding_model: "blake2b-ngram-hash-768",
            embedding_dimension: 768,
            document_storage_provider: "neon_db",
            r2_configured: false,
            max_upload_file_bytes: 15728640,
            chunk_size: 500,
            chunk_overlap: 100,
            rag_top_k: 5,
            rag_min_similarity: 0.15,
            rag_max_context_chars: 4000,
            max_output_tokens: 768,
            gemini_timeout_seconds: 20,
            chat_max_question_chars: 2000,
            chat_rate_limit_max_requests: 20,
            chat_rate_limit_window_seconds: 60,
            tinylm_loaded: false,
          }),
          { status: 200 },
        );
      }
      if (url.includes("/api/admin/employees?")) {
        return new Response(
          JSON.stringify({
            items: offboardConfirmed
              ? []
              : [
                  {
                    id: "user:u-off-1",
                    user_id: "u-off-1",
                    invitation_id: null,
                    email: "offboard@warp.invalid",
                    full_name: "Offboard Synthetic",
                    status: "active",
                    is_active: true,
                    has_activation_code: false,
                    expires_at: null,
                    created_at: "2026-12-02T00:00:00Z",
                    last_login_at: null,
                  },
                ],
            total: offboardConfirmed ? 0 : 1,
          }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/admin/employees/u-off-1/offboard")) {
        if (bodyObj.dry_run) {
          offboardDryRunSeen = true;
          return new Response(
            JSON.stringify({
              dry_run: true,
              already_deleted: false,
              employee_id: "u-off-1",
              conversations: 2,
              messages: 4,
              citations: 1,
              feedback: 1,
              permanent_memories: 1,
              temporary_memories: 1,
              private_notes: 0,
              usage_events: 2,
              refresh_tokens: 1,
              invitations: 1,
              tenant_provisioning_jobs: 1,
              tenant_mappings: 1,
              neon_project_id: "proj-synth-offboard",
              neon_project_deleted: false,
            }),
            { status: 200 },
          );
        }
        offboardConfirmed = true;
        return new Response(
          JSON.stringify({
            dry_run: false,
            already_deleted: false,
            employee_id: "u-off-1",
            conversations: 2,
            messages: 4,
            citations: 1,
            feedback: 1,
            permanent_memories: 1,
            temporary_memories: 1,
            private_notes: 0,
            usage_events: 2,
            refresh_tokens: 1,
            invitations: 1,
            tenant_provisioning_jobs: 1,
            tenant_mappings: 1,
            neon_project_id: "proj-synth-offboard",
            neon_project_deleted: true,
          }),
          { status: 200 },
        );
      }
      return new Response(null, { status: 404 });
    });

    renderAppAt(["/login/admin"]);
    await user.type(screen.getByLabelText(/Email address/i), "admin@warp.test");
    await user.type(screen.getByLabelText(/^Password$/i), "AdminStrong123");
    await user.click(screen.getByRole("button", { name: /Sign In to Admin Console/i }));

    await waitFor(() =>
      expect(screen.getByText(/Administrator MFA Verification/i)).toBeInTheDocument(),
    );
    expect(controlledInputWarnings).toEqual([]);
    await user.type(screen.getByLabelText(/Authenticator or Recovery Code/i), "123456");
    await user.click(screen.getByRole("button", { name: /Verify MFA Code/i }));
    await waitFor(() => expect(screen.getByText(/Workspace Overview/i)).toBeInTheDocument());

    await user.click(screen.getByRole("link", { name: /^Settings$/i }));
    await user.click(await screen.findByRole("button", { name: /Enroll Authenticator MFA/i }));
    await waitFor(() =>
      expect(screen.getByText("JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP")).toBeInTheDocument(),
    );
    await user.type(screen.getByLabelText(/Current Password/i), "AdminStrong123");
    await user.type(screen.getByLabelText(/6-Digit Authenticator Code/i), "654321");
    await user.click(screen.getByRole("button", { name: /Verify & Enable MFA/i }));
    await waitFor(() => expect(screen.getByText("ABCD-EFGH")).toBeInTheDocument());
    await user.click(screen.getByRole("button", { name: /I Have Saved These Codes/i }));

    await user.click(screen.getByRole("link", { name: /^Employees$/i }));
    await user.click(await screen.findByRole("button", { name: /^Offboard$/i }));
    await waitFor(() => expect(screen.getByText(/proj-synth-offboard/i)).toBeInTheDocument());
    expect(offboardDryRunSeen).toBe(true);
    await user.click(screen.getByRole("button", { name: /Permanently Delete & Offboard/i }));
    await waitFor(() => expect(offboardConfirmed).toBe(true));
  });
});
