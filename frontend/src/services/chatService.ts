import { apiRequest } from "@/services/apiClient";
import type {
  ChatAskResponse,
  ConversationDeleteResponse,
  ConversationDetailResponse,
  ConversationListResponse,
  ConversationSummary,
  FeedbackOut,
  FeedbackRating,
} from "@/types/api";

export const chatService = {
  listConversations(limit = 50, offset = 0, signal?: AbortSignal): Promise<ConversationListResponse> {
    return apiRequest<ConversationListResponse>(
      `/api/chat/conversations?limit=${limit}&offset=${offset}`,
      { signal },
    );
  },

  getConversation(conversationId: string, signal?: AbortSignal): Promise<ConversationDetailResponse> {
    return apiRequest<ConversationDetailResponse>(`/api/chat/conversations/${conversationId}`, {
      signal,
    });
  },

  askQuestion(payload: { question: string; conversation_id?: string | null }): Promise<ChatAskResponse> {
    return apiRequest<ChatAskResponse>("/api/chat/ask", {
      method: "POST",
      body: {
        question: payload.question,
        ...(payload.conversation_id ? { conversation_id: payload.conversation_id } : {}),
      },
    });
  },

  renameConversation(conversationId: string, title: string): Promise<ConversationSummary> {
    return apiRequest<ConversationSummary>(`/api/chat/conversations/${conversationId}`, {
      method: "PATCH",
      body: { title },
    });
  },

  deleteConversation(conversationId: string): Promise<ConversationDeleteResponse> {
    return apiRequest<ConversationDeleteResponse>(`/api/chat/conversations/${conversationId}`, {
      method: "DELETE",
    });
  },

  submitFeedback(
    messageId: string,
    payload: { rating: FeedbackRating; reason?: string | null },
  ): Promise<FeedbackOut> {
    return apiRequest<FeedbackOut>(`/api/chat/messages/${messageId}/feedback`, {
      method: "POST",
      body: payload,
    });
  },
};
