import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  BookOpen,
  Brain,
  Check,
  Copy,
  Edit3,
  Loader2,
  LogOut,
  Menu,
  MessageSquarePlus,
  Search,
  Send,
  ShieldCheck,
  Sparkles,
  ThumbsDown,
  ThumbsUp,
  Trash2,
  X,
} from "lucide-react";
import { useAuth } from "@/app/AuthContext";
import { BrandMark } from "@/components/BrandMark";
import { MarkdownMessage } from "@/components/MarkdownMessage";
import { EmptyState, ErrorBanner } from "@/components/StateFeedback";
import { ThemeToggle } from "@/components/ThemeToggle";
import { Badge, Button, Card, Dialog, Input, Skeleton, Textarea } from "@/components/ui";
import { CitationModal } from "@/features/chat/CitationModal";
import { ApiError, getFriendlyErrorMessage } from "@/services/apiClient";
import { chatService } from "@/services/chatService";
import {
  isMemoryDisabledError,
  memoryService,
  type EmployeeMemoryCategory,
} from "@/services/memoryService";
import type { ChatMessageOut, CitationOut, ConversationSummary, FeedbackRating } from "@/types/api";
import { cn } from "@/utils/cn";
import { formatDateTime, formatLatencyMs } from "@/utils/format";

const SUGGESTED_PROMPTS = [
  "How many annual PTO days do full-time employees accrue, and what is the carryover rule?",
  "What are the core collaboration hours and approved hybrid in-office days?",
  "What is the daily domestic meal reimbursement limit and receipt threshold?",
  "What approvals are required for working remotely from outside the country?",
];

export function EmployeeChatPage() {
  const { user, logout } = useAuth();
  const queryClient = useQueryClient();

  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [activeConversationId, setActiveConversationId] = useState<string | null>(null);
  const [searchTerm, setSearchTerm] = useState("");
  const [draftQuestion, setDraftQuestion] = useState("");
  const [chatError, setChatError] = useState<string | null>(null);
  const [copiedMsgId, setCopiedMsgId] = useState<string | null>(null);
  const [inspectedCitation, setInspectedCitation] = useState<CitationOut | null>(null);

  const [renamingConv, setRenamingConv] = useState<ConversationSummary | null>(null);
  const [renameTitle, setRenameTitle] = useState("");
  const [deletingConv, setDeletingConv] = useState<ConversationSummary | null>(null);

  const [feedbackDraftMsgId, setFeedbackDraftMsgId] = useState<string | null>(null);
  const [feedbackRatingDraft, setFeedbackRatingDraft] = useState<FeedbackRating>("helpful");
  const [feedbackReason, setFeedbackReason] = useState("");
  const [memoryDialogOpen, setMemoryDialogOpen] = useState(false);
  const [memoryFeatureDisabled, setMemoryFeatureDisabled] = useState(false);
  const [memoryDraft, setMemoryDraft] = useState("");
  const [memoryError, setMemoryError] = useState<string | null>(null);

  const conversationsQuery = useQuery({
    queryKey: ["employee-conversations"],
    queryFn: ({ signal }) => chatService.listConversations(50, 0, signal),
  });

  const memoriesQuery = useQuery({
    queryKey: ["employee-memories"],
    queryFn: async ({ signal }) => {
      try {
        const res = await memoryService.listMemories(signal);
        setMemoryFeatureDisabled(false);
        return res;
      } catch (err) {
        if (isMemoryDisabledError(err)) {
          setMemoryFeatureDisabled(true);
          setMemoryError(null);
        }
        throw err;
      }
    },
    enabled: memoryDialogOpen && !memoryFeatureDisabled,
    retry: (failureCount, err) => {
      if (
        err instanceof ApiError &&
        (err.status === 503 || err.status === 401 || err.status === 403 || err.status === 404)
      ) {
        return false;
      }
      return failureCount < 1;
    },
  });

  const memoryDisabled =
    memoryFeatureDisabled ||
    isMemoryDisabledError(memoriesQuery.error);

  const activeConversationQuery = useQuery({
    queryKey: ["employee-conversation", activeConversationId],
    queryFn: ({ signal }) => chatService.getConversation(activeConversationId!, signal),
    enabled: activeConversationId !== null,
  });

  const askMutation = useMutation({
    mutationFn: (payload: { question: string; conversation_id?: string | null }) =>
      chatService.askQuestion(payload),
    onSuccess: (res) => {
      setChatError(null);
      setDraftQuestion("");
      setActiveConversationId(res.conversation_id);
      void queryClient.invalidateQueries({ queryKey: ["employee-conversations"] });
      if (!memoryFeatureDisabled) {
        void queryClient.invalidateQueries({ queryKey: ["employee-memories"] });
      }
      void queryClient.invalidateQueries({ queryKey: ["employee-conversation", res.conversation_id] });
    },
    onError: (err) => {
      setChatError(getFriendlyErrorMessage(err, "Unable to generate response."));
    },
  });

  const saveMemoryMutation = useMutation({
    mutationFn: (content: string) => memoryService.createPermanentMemory(content),
    onSuccess: () => {
      setMemoryDraft("");
      setMemoryError(null);
      void queryClient.invalidateQueries({ queryKey: ["employee-memories"] });
    },
    onError: (err) => {
      if (isMemoryDisabledError(err)) {
        setMemoryFeatureDisabled(true);
        setMemoryError(null);
        return;
      }
      setMemoryError(getFriendlyErrorMessage(err, "Unable to save this memory."));
    },
  });

  const deleteMemoryMutation = useMutation({
    mutationFn: (item: { id: string; category: EmployeeMemoryCategory }) =>
      memoryService.deleteMemory(item.id, item.category),
    onSuccess: () => {
      setMemoryError(null);
      void queryClient.invalidateQueries({ queryKey: ["employee-memories"] });
    },
    onError: (err) => {
      if (isMemoryDisabledError(err)) {
        setMemoryFeatureDisabled(true);
        setMemoryError(null);
        return;
      }
      setMemoryError(getFriendlyErrorMessage(err, "Unable to delete this memory."));
    },
  });

  const renameMutation = useMutation({
    mutationFn: ({ id, title }: { id: string; title: string }) =>
      chatService.renameConversation(id, title),
    onSuccess: () => {
      setRenamingConv(null);
      void queryClient.invalidateQueries({ queryKey: ["employee-conversations"] });
      if (activeConversationId) {
        void queryClient.invalidateQueries({
          queryKey: ["employee-conversation", activeConversationId],
        });
      }
    },
    onError: (err) => setChatError(getFriendlyErrorMessage(err)),
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => chatService.deleteConversation(id),
    onSuccess: (_res, deletedId) => {
      setDeletingConv(null);
      if (activeConversationId === deletedId) {
        setActiveConversationId(null);
      }
      void queryClient.invalidateQueries({ queryKey: ["employee-conversations"] });
    },
    onError: (err) => setChatError(getFriendlyErrorMessage(err)),
  });

  const feedbackMutation = useMutation({
    mutationFn: ({ messageId, rating, reason }: { messageId: string; rating: FeedbackRating; reason?: string }) =>
      chatService.submitFeedback(messageId, { rating, reason: reason || undefined }),
    onSuccess: () => {
      setFeedbackDraftMsgId(null);
      setFeedbackReason("");
      if (activeConversationId) {
        void queryClient.invalidateQueries({
          queryKey: ["employee-conversation", activeConversationId],
        });
      }
    },
    onError: (err) => setChatError(getFriendlyErrorMessage(err)),
  });

  const filteredConversations = useMemo(() => {
    const items = conversationsQuery.data?.items ?? [];
    const q = searchTerm.trim().toLowerCase();
    if (!q) return items;
    return items.filter((c) => c.title.toLowerCase().includes(q));
  }, [conversationsQuery.data, searchTerm]);

  const handleSend = (questionText?: string) => {
    const clean = (questionText ?? draftQuestion).trim();
    if (!clean || askMutation.isPending) return;
    if (clean.length > 2000) {
      setChatError("Question cannot exceed 2,000 characters.");
      return;
    }
    setChatError(null);
    askMutation.mutate({ question: clean, conversation_id: activeConversationId });
  };

  const handleCopy = async (msg: ChatMessageOut) => {
    try {
      await navigator.clipboard.writeText(msg.content);
      setCopiedMsgId(msg.id);
      setTimeout(() => setCopiedMsgId((prev) => (prev === msg.id ? null : prev)), 1800);
    } catch {
      // Clipboard fallback ignored cleanly
    }
  };

  const renderSidebar = (isMobileDrawer: boolean) => (
    <div className="flex h-full flex-col bg-sidebar text-sidebar-foreground">
      <div className="flex items-center justify-between border-b border-sidebar-border px-4 py-3.5">
        <BrandMark to="/employee/chat" />
        {isMobileDrawer && (
          <button
            type="button"
            className="rounded-md p-1.5 text-muted-foreground hover:text-foreground"
            onClick={() => setMobileMenuOpen(false)}
            aria-label="Close sidebar"
          >
            <X className="h-4 w-4" />
          </button>
        )}
      </div>

      <div className="space-y-2.5 p-3">
        <Button
          className="w-full justify-start"
          onClick={() => {
            setActiveConversationId(null);
            setChatError(null);
            setMobileMenuOpen(false);
          }}
        >
          <MessageSquarePlus className="h-4 w-4" aria-hidden="true" />
          New chat
        </Button>

        <Button
          variant="outline"
          className="w-full justify-between"
          onClick={() => {
            setMemoryError(null);
            setMemoryDialogOpen(true);
            setMobileMenuOpen(false);
          }}
        >
          <span className="flex items-center gap-2">
            <Brain className="h-4 w-4" aria-hidden="true" />
            My Memory
          </span>
          {memoryDisabled && <Badge variant="neutral">Off</Badge>}
        </Button>

        <div className="relative">
          <Search className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" aria-hidden="true" />
          <Input
            type="search"
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            placeholder="Search conversations..."
            aria-label="Search conversations"
            className="h-9 bg-background pl-8 text-xs"
          />
        </div>
      </div>

      <div className="flex-1 overflow-y-auto px-2 pb-3">
        {conversationsQuery.isLoading ? (
          <div className="space-y-2 p-2">
            <Skeleton className="h-10 w-full" />
            <Skeleton className="h-10 w-full" />
          </div>
        ) : conversationsQuery.isError ? (
          <div className="p-2 text-xs text-destructive">
            {getFriendlyErrorMessage(conversationsQuery.error)}
          </div>
        ) : filteredConversations.length === 0 ? (
          <p className="px-3 py-6 text-center text-xs text-muted-foreground">
            {searchTerm ? "No matching conversations." : "No conversations yet. Ask your first question!"}
          </p>
        ) : (
          <ul className="space-y-1">
            {filteredConversations.map((conv) => {
              const isSelected = conv.id === activeConversationId;
              return (
                <li
                  key={conv.id}
                  className={cn(
                    "group flex items-center justify-between gap-1 rounded-lg px-2.5 py-2 text-sm transition-colors",
                    isSelected
                      ? "bg-accent text-accent-foreground font-medium"
                      : "hover:bg-muted/70 text-foreground",
                  )}
                >
                  <button
                    type="button"
                    onClick={() => {
                      setActiveConversationId(conv.id);
                      setChatError(null);
                      setMobileMenuOpen(false);
                    }}
                    className="min-w-0 flex-1 text-left"
                  >
                    <p className="truncate text-xs font-medium">{conv.title}</p>
                    <p className="mt-0.5 text-[11px] text-muted-foreground">
                      {conv.message_count} msgs
                    </p>
                  </button>
                  <div className="flex shrink-0 items-center gap-0.5 opacity-100 sm:opacity-0 sm:group-hover:opacity-100">
                    <button
                      type="button"
                      onClick={() => {
                        setRenamingConv(conv);
                        setRenameTitle(conv.title);
                      }}
                      aria-label={`Rename ${conv.title}`}
                      className="rounded p-1 text-muted-foreground hover:text-foreground"
                    >
                      <Edit3 className="h-3.5 w-3.5" />
                    </button>
                    <button
                      type="button"
                      onClick={() => setDeletingConv(conv)}
                      aria-label={`Delete ${conv.title}`}
                      className="rounded p-1 text-muted-foreground hover:text-destructive"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      <div className="border-t border-sidebar-border px-4 py-3 text-xs text-muted-foreground">
        <div className="flex items-center gap-2">
          <ShieldCheck className="h-4 w-4 shrink-0 text-emerald-600" aria-hidden="true" />
          <span>Grounded company Q&amp;A</span>
        </div>
      </div>
    </div>
  );

  const messages = activeConversationQuery.data?.messages ?? [];

  return (
    <div className="flex h-screen overflow-hidden bg-background text-foreground">
      {/* Desktop Sidebar */}
      <aside className="hidden w-72 shrink-0 border-r border-sidebar-border lg:block">
        {renderSidebar(false)}
      </aside>

      {/* Mobile Drawer */}
      {mobileMenuOpen && (
        <div className="fixed inset-0 z-50 flex lg:hidden">
          <div className="fixed inset-0 bg-black/50" onClick={() => setMobileMenuOpen(false)} />
          <aside className="relative z-10 w-72 max-w-[85vw] border-r border-sidebar-border">
            {renderSidebar(true)}
          </aside>
        </div>
      )}

      {/* Main Workspace */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 shrink-0 items-center justify-between gap-3 border-b border-border bg-card px-4">
          <div className="flex min-w-0 flex-1 items-center gap-2.5">
            <button
              type="button"
              onClick={() => setMobileMenuOpen(true)}
              aria-label="Open conversations menu"
              className="rounded-md p-2 text-muted-foreground hover:bg-muted lg:hidden"
            >
              <Menu className="h-5 w-5" />
            </button>
            <h1 className="truncate text-sm font-semibold text-foreground sm:text-base">
              {activeConversationQuery.data?.title || "WarpDrive Assistant"}
            </h1>
          </div>
          <div className="flex shrink-0 items-center gap-2 sm:gap-3">
            <div className="min-w-0 max-w-[140px] text-right text-xs sm:max-w-[220px]">
              <p className="truncate font-semibold text-foreground">{user?.full_name}</p>
              <p className="truncate text-muted-foreground">{user?.email}</p>
            </div>
            <ThemeToggle />
            <Button
              variant="outline"
              size="sm"
              aria-label="Sign out"
              onClick={() => void logout()}
            >
              <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
              <span className="hidden sm:inline">Sign out</span>
            </Button>
          </div>
        </header>

        {/* Scrollable Message Area */}
        <main className="flex-1 overflow-y-auto px-4 py-6 sm:px-6">
          <div className="mx-auto max-w-3xl space-y-6">
            {chatError && (
              <ErrorBanner
                title="Assistant notice"
                message={chatError}
                onRetry={draftQuestion.trim() ? () => handleSend() : undefined}
              />
            )}

            {activeConversationId === null && messages.length === 0 ? (
              <div className="space-y-6 py-6">
                <div className="text-center">
                  <div className="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-xl bg-primary/15 text-primary">
                    <Sparkles className="h-6 w-6" aria-hidden="true" />
                  </div>
                  <h2 className="text-2xl font-bold tracking-tight text-foreground">
                    Ask about approved company documents
                  </h2>
                  <p className="mx-auto mt-2 max-w-xl text-sm text-muted-foreground">
                    Answers are synthesized strictly from indexed company files with source citations. Conversations you remove are hidden from your history while remaining accessible to authorized administrators for audit.
                  </p>
                </div>

                <div className="grid gap-3 sm:grid-cols-2">
                  {SUGGESTED_PROMPTS.map((prompt) => (
                    <button
                      key={prompt}
                      type="button"
                      onClick={() => handleSend(prompt)}
                      className="rounded-xl border border-border bg-card p-4 text-left text-sm text-foreground shadow-sm transition-colors hover:border-primary/50 hover:bg-accent/40"
                    >
                      {prompt}
                    </button>
                  ))}
                </div>
              </div>
            ) : activeConversationQuery.isLoading ? (
              <div className="space-y-4">
                <Skeleton className="h-14 w-3/4 self-end" />
                <Skeleton className="h-32 w-full" />
              </div>
            ) : activeConversationQuery.isError ? (
              <ErrorBanner
                message={getFriendlyErrorMessage(activeConversationQuery.error)}
                onRetry={() => void activeConversationQuery.refetch()}
              />
            ) : messages.length === 0 ? (
              <EmptyState
                title="Empty conversation"
                description="Ask a question below to retrieve information from approved documents."
              />
            ) : (
              <div className="space-y-6">
                {messages.map((msg) => {
                  const isUser = msg.role === "user";
                  if (isUser) {
                    return (
                      <div key={msg.id} className="flex justify-end">
                        <div className="max-w-[85%] rounded-2xl bg-primary px-4 py-3 text-sm text-primary-foreground shadow-sm">
                          <p className="whitespace-pre-wrap">{msg.content}</p>
                        </div>
                      </div>
                    );
                  }

                  return (
                    <Card key={msg.id} className="p-5">
                      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                        <div>
                          {msg.latency_ms !== null && (
                            <span className="text-xs text-muted-foreground">
                              {formatLatencyMs(msg.latency_ms)}
                            </span>
                          )}
                        </div>
                        <span className="text-xs text-muted-foreground">
                          {formatDateTime(msg.created_at)}
                        </span>
                      </div>

                      <MarkdownMessage content={msg.content} />

                      {/* Citations */}
                      {msg.citations.length > 0 && (
                        <div className="mt-4 border-t border-border pt-3">
                          <p className="mb-2 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                            <BookOpen className="h-3.5 w-3.5" aria-hidden="true" />
                            Sources ({msg.citations.length})
                          </p>
                          <div className="grid gap-2 sm:grid-cols-2">
                            {msg.citations.map((cit) => (
                              <button
                                key={cit.id}
                                type="button"
                                onClick={() => setInspectedCitation(cit)}
                                className="flex items-start justify-between gap-2 rounded-lg border border-border bg-muted/40 p-2.5 text-left text-xs transition-colors hover:border-primary/50 hover:bg-accent/40"
                              >
                                <div className="min-w-0">
                                  <p className="truncate font-semibold text-foreground">
                                    {cit.document_title}
                                  </p>
                                  <p className="truncate text-muted-foreground">
                                    {cit.original_filename}
                                    {cit.page_number ? ` • p.${cit.page_number}` : ""}
                                  </p>
                                </div>
                                <span className="shrink-0 font-mono text-[11px] text-primary">
                                  {(cit.source_relevance_score * 100).toFixed(0)}%
                                </span>
                              </button>
                            ))}
                          </div>
                        </div>
                      )}

                      {/* Actions: Copy & Feedback */}
                      <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-border pt-3">
                        <div className="flex items-center gap-2">
                          <Button
                            variant="ghost"
                            size="sm"
                            onClick={() => void handleCopy(msg)}
                          >
                            {copiedMsgId === msg.id ? (
                              <Check className="h-3.5 w-3.5 text-emerald-600" aria-hidden="true" />
                            ) : (
                              <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                            )}
                            {copiedMsgId === msg.id ? "Copied" : "Copy"}
                          </Button>
                        </div>

                        {msg.feedback ? (
                          <div className="flex items-center gap-2 text-xs text-muted-foreground">
                            <Badge variant={msg.feedback.rating === "helpful" ? "success" : "destructive"}>
                              Feedback: {msg.feedback.rating}
                            </Badge>
                            {msg.feedback.reason && <span className="italic">“{msg.feedback.reason}”</span>}
                          </div>
                        ) : (
                          <div className="flex items-center gap-1.5">
                            <span className="text-xs text-muted-foreground">Was this helpful?</span>
                            <Button
                              variant="outline"
                              size="sm"
                              aria-label="Thumbs up"
                              onClick={() => {
                                setFeedbackDraftMsgId(msg.id);
                                setFeedbackRatingDraft("helpful");
                              }}
                            >
                              <ThumbsUp className="h-3.5 w-3.5" />
                            </Button>
                            <Button
                              variant="outline"
                              size="sm"
                              aria-label="Thumbs down"
                              onClick={() => {
                                setFeedbackDraftMsgId(msg.id);
                                setFeedbackRatingDraft("unhelpful");
                              }}
                            >
                              <ThumbsDown className="h-3.5 w-3.5" />
                            </Button>
                          </div>
                        )}
                      </div>

                      {/* Optional Feedback Reason Drawer */}
                      {feedbackDraftMsgId === msg.id && !msg.feedback && (
                        <div className="mt-3 space-y-2 rounded-lg border border-border bg-muted/40 p-3">
                          <p className="text-xs font-medium text-foreground">
                            Submit “{feedbackRatingDraft}” feedback (reason optional):
                          </p>
                          <Input
                            value={feedbackReason}
                            onChange={(e) => setFeedbackReason(e.target.value)}
                            placeholder="What worked well or could be clearer?"
                            aria-label="Feedback reason"
                          />
                          <div className="flex justify-end gap-2">
                            <Button
                              size="sm"
                              variant="ghost"
                              onClick={() => {
                                setFeedbackDraftMsgId(null);
                                setFeedbackReason("");
                              }}
                            >
                              Cancel
                            </Button>
                            <Button
                              size="sm"
                              disabled={feedbackMutation.isPending}
                              onClick={() =>
                                feedbackMutation.mutate({
                                  messageId: msg.id,
                                  rating: feedbackRatingDraft,
                                  reason: feedbackReason.trim() || undefined,
                                })
                              }
                            >
                              {feedbackMutation.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                              Submit feedback
                            </Button>
                          </div>
                        </div>
                      )}
                    </Card>
                  );
                })}
              </div>
            )}

            {askMutation.isPending && (
              <Card className="flex items-center gap-3 p-4 text-sm text-muted-foreground">
                <Loader2 className="h-4 w-4 animate-spin text-primary" aria-hidden="true" />
                Searching approved documents and preparing grounded reply...
              </Card>
            )}
          </div>
        </main>

        {/* Bottom Prompt Composer */}
        <div className="shrink-0 border-t border-border bg-card p-3 sm:p-4">
          <form
            className="mx-auto max-w-3xl"
            onSubmit={(e) => {
              e.preventDefault();
              handleSend();
            }}
          >
            <div className="flex flex-col gap-2 sm:flex-row sm:items-end">
              <Textarea
                value={draftQuestion}
                onChange={(e) => setDraftQuestion(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    handleSend();
                  }
                }}
                placeholder="Ask a question about company policies, leave, expenses, or IT..."
                aria-label="Ask a question"
                rows={2}
                maxLength={2000}
                className="min-h-[56px] flex-1 resize-none"
              />
              <Button
                type="submit"
                disabled={askMutation.isPending || !draftQuestion.trim()}
                className="shrink-0 sm:h-11"
              >
                {askMutation.isPending ? (
                  <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                ) : (
                  <Send className="h-4 w-4" aria-hidden="true" />
                )}
                Send
              </Button>
            </div>
            <div className="mt-1.5 flex items-center justify-between text-[11px] text-muted-foreground">
              <span>Press Enter to send, Shift+Enter for new line</span>
              <span>{draftQuestion.length}/2000</span>
            </div>
          </form>
        </div>
      </div>


      {/* Employee Memory Manager */}
      <Dialog
        open={memoryDialogOpen}
        onClose={() => setMemoryDialogOpen(false)}
        title="My Memory"
        description={
          memoryDisabled
            ? "Cross-chat employee memory is temporarily disabled."
            : "Review and manage facts saved from your chats. Memories belong only to your employee account."
        }
        size="xl"
      >
        <div className="space-y-4">
          {!memoryDisabled && !memoriesQuery.isLoading && !memoriesQuery.isError && (
            <form
              className="space-y-2 rounded-lg border border-border bg-muted/30 p-3"
              onSubmit={(e) => {
                e.preventDefault();
                const content = memoryDraft.trim();
                if (content) saveMemoryMutation.mutate(content);
              }}
            >
              <label className="text-sm font-medium text-foreground" htmlFor="employee-memory-input">
                Save a permanent memory
              </label>
              <Input
                id="employee-memory-input"
                value={memoryDraft}
                onChange={(e) => setMemoryDraft(e.target.value)}
                placeholder="For example: My name is Sriharan."
                maxLength={2000}
                required
              />
              <div className="flex justify-end">
                <Button type="submit" size="sm" disabled={saveMemoryMutation.isPending || !memoryDraft.trim()}>
                  {saveMemoryMutation.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                  Save memory
                </Button>
              </div>
            </form>
          )}

          {memoryError && !memoryDisabled && (
            <div className="rounded-lg border border-destructive/30 bg-destructive/5 p-3 text-sm text-destructive">
              {memoryError}
            </div>
          )}

          {memoryDisabled ? (
            <div className="space-y-2 rounded-lg border border-border bg-muted/30 p-4 text-sm" role="status">
              <div className="flex items-center gap-2 font-medium text-foreground">
                <Brain className="h-4 w-4 text-muted-foreground" aria-hidden="true" />
                <span>Employee memory is temporarily disabled</span>
              </div>
              <p className="text-muted-foreground">
                Your administrator has temporarily turned off cross-chat employee memory. Normal policy
                Q&amp;A, document citations, and conversation history continue to work normally.
              </p>
            </div>
          ) : memoriesQuery.isLoading ? (
            <div className="space-y-2">
              <Skeleton className="h-16 w-full" />
              <Skeleton className="h-16 w-full" />
            </div>
          ) : memoriesQuery.isError ? (
            <div className="space-y-2 rounded-lg border border-border p-4 text-sm">
              <p className="font-medium text-foreground">Unable to load employee memories</p>
              <p className="text-muted-foreground">
                {getFriendlyErrorMessage(
                  memoriesQuery.error,
                  "Your employee memory database is temporarily unavailable.",
                )}
              </p>
              <Button size="sm" variant="outline" onClick={() => void memoriesQuery.refetch()}>
                Retry
              </Button>
            </div>
          ) : (memoriesQuery.data?.memories.length ?? 0) === 0 ? (
            <div className="rounded-lg border border-dashed border-border p-6 text-center">
              <Brain className="mx-auto h-7 w-7 text-muted-foreground" aria-hidden="true" />
              <p className="mt-2 text-sm font-medium text-foreground">No memories saved yet</p>
              <p className="mt-1 text-xs text-muted-foreground">
                You can save one above or tell the assistant, “Remember my name as Sriharan.”
              </p>
            </div>
          ) : (
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <p className="text-sm font-medium text-foreground">Saved memories</p>
                <span className="text-xs text-muted-foreground">
                  {memoriesQuery.data?.total ?? 0} total
                </span>
              </div>
              {memoriesQuery.data?.memories.map((item) => (
                <Card key={item.id} className="flex items-start justify-between gap-3 p-3">
                  <div className="min-w-0 space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge variant={item.category === "permanent" ? "success" : "neutral"}>
                        {item.category === "permanent" ? "Permanent" : "Temporary"}
                      </Badge>
                      {item.category === "temporary" && (
                        <Badge
                          variant={
                            item.status === "completed"
                              ? "success"
                              : item.status === "cancelled"
                                ? "warning"
                                : "neutral"
                          }
                        >
                          {item.status === "completed"
                            ? "Completed"
                            : item.status === "cancelled"
                              ? "Cancelled"
                              : "Active"}
                        </Badge>
                      )}
                      <span className="text-[11px] text-muted-foreground">
                        {item.recorded_date}
                      </span>
                    </div>
                    <p
                      className={cn(
                        "break-words text-sm",
                        item.category === "temporary" && item.status === "completed"
                          ? "text-muted-foreground line-through"
                          : "text-foreground",
                      )}
                    >
                      {item.content}
                    </p>
                    {item.expires_at && (
                      <p className="text-[11px] text-muted-foreground">
                        Expires {formatDateTime(item.expires_at)}
                      </p>
                    )}
                  </div>
                  <Button
                    size="sm"
                    variant="ghost"
                    className="shrink-0 text-destructive hover:text-destructive"
                    disabled={deleteMemoryMutation.isPending}
                    onClick={() => deleteMemoryMutation.mutate({ id: item.id, category: item.category })}
                  >
                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                    Delete
                  </Button>
                </Card>
              ))}
            </div>
          )}
        </div>
      </Dialog>

      {/* Citation Inspector Dialog */}
      <CitationModal citation={inspectedCitation} onClose={() => setInspectedCitation(null)} />

      {/* Rename Conversation Dialog */}
      <Dialog
        open={renamingConv !== null}
        onClose={() => setRenamingConv(null)}
        title="Rename Conversation"
      >
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            if (renamingConv && renameTitle.trim()) {
              renameMutation.mutate({ id: renamingConv.id, title: renameTitle.trim() });
            }
          }}
        >
          <Input
            value={renameTitle}
            onChange={(e) => setRenameTitle(e.target.value)}
            aria-label="Conversation title"
            maxLength={200}
            required
          />
          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={() => setRenamingConv(null)}>
              Cancel
            </Button>
            <Button type="submit" disabled={renameMutation.isPending || !renameTitle.trim()}>
              Save title
            </Button>
          </div>
        </form>
      </Dialog>

      {/* Soft Delete Confirmation Dialog */}
      <Dialog
        open={deletingConv !== null}
        onClose={() => setDeletingConv(null)}
        title="Remove Conversation From Your View"
        description="Please review our retention policy before removing this thread."
      >
        <div className="space-y-4 text-sm text-muted-foreground">
          <p>
            Removing <strong className="text-foreground">“{deletingConv?.title}”</strong> hides it from your personal conversation history and employee search.
          </p>
          <p className="rounded-lg border border-border bg-muted/50 p-3 text-xs">
            Administrative Audit Notice: To maintain compliance and citation traceability, deleted conversations remain retained for authorized administrator review.
          </p>
          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={() => setDeletingConv(null)}>
              Cancel
            </Button>
            <Button
              variant="destructive"
              disabled={deleteMutation.isPending}
              onClick={() => deletingConv && deleteMutation.mutate(deletingConv.id)}
            >
              Remove from view
            </Button>
          </div>
        </div>
      </Dialog>
    </div>
  );
}
