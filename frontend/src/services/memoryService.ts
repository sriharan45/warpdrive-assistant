import { ApiError, apiRequest } from "@/services/apiClient";

export type EmployeeMemoryCategory = "permanent" | "temporary";

export interface EmployeeMemoryRecord {
  id: string;
  category: EmployeeMemoryCategory;
  content: string;
  memory_type: string;
  status: string;
  recorded_date: string | null;
  event_at: string | null;
  expires_at: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface EmployeeMemoryListResponse {
  memories: EmployeeMemoryRecord[];
  total: number;
}

export function isMemoryDisabledError(err: unknown): boolean {
  return (
    err instanceof ApiError &&
    err.status === 503 &&
    (err.errorCode === "memory_disabled" || /disabled/i.test(err.message))
  );
}

export const memoryService = {
  listMemories(signal?: AbortSignal): Promise<EmployeeMemoryListResponse> {
    return apiRequest<EmployeeMemoryListResponse>("/api/memories?category=all&limit=100", { signal });
  },

  createPermanentMemory(content: string): Promise<EmployeeMemoryRecord> {
    return apiRequest<EmployeeMemoryRecord>("/api/memories", {
      method: "POST",
      body: { category: "permanent", content },
    });
  },

  deleteMemory(id: string, category: EmployeeMemoryCategory): Promise<{ deleted: boolean; id: string; category: EmployeeMemoryCategory }> {
    return apiRequest<{ deleted: boolean; id: string; category: EmployeeMemoryCategory }>("/api/memories/" + encodeURIComponent(id) + "?category=" + category, {
      method: "DELETE",
    });
  },
};
