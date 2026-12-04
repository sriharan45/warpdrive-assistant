import type { DocumentSummary, RefreshResponse } from "@/types/api";

const RAW_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? "";
export const API_BASE_URL = RAW_BASE.replace(/\/+$/, "");

export class ApiError extends Error {
  status: number;
  errorCode: string;
  retryAfterSeconds: number | null;

  constructor(
    message: string,
    status: number,
    errorCode = "api_error",
    retryAfterSeconds: number | null = null,
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.errorCode = errorCode;
    this.retryAfterSeconds = retryAfterSeconds;
  }
}

let inMemoryAccessToken: string | null = null;
let refreshInFlight: Promise<string | null> | null = null;
let sessionExpiredHandler: (() => void) | null = null;

export function setAccessToken(token: string | null): void {
  inMemoryAccessToken = token;
}

export function getAccessToken(): string | null {
  return inMemoryAccessToken;
}

export function registerSessionExpiredHandler(fn: (() => void) | null): void {
  sessionExpiredHandler = fn;
}

export function buildApiUrl(path: string): string {
  const normalized = path.startsWith("/") ? path : `/${path}`;
  return `${API_BASE_URL}${normalized}`;
}

export function getFriendlyErrorMessage(err: unknown, fallback = "Something went wrong."): string {
  if (err instanceof ApiError) {
    if (err.status === 0) {
      return "Unable to reach the backend server. If the server is starting up from cold sleep, please retry in a moment.";
    }
    if (err.status === 429) {
      return err.retryAfterSeconds
        ? `${err.message} Retry in ${err.retryAfterSeconds}s.`
        : err.message;
    }
    if (err.status === 504) {
      return "The AI response took too long and timed out. Please try again cleanly.";
    }
    if (err.status === 503) {
      return err.message || "The service is temporarily unavailable or waking up. Please retry shortly.";
    }
    return err.message;
  }
  if (err instanceof Error && err.message) {
    return err.message;
  }
  return fallback;
}

async function parseErrorResponse(res: Response): Promise<ApiError> {
  const rawRetry = res.headers.get("retry-after");
  const retryAfter = rawRetry && /^\d+$/.test(rawRetry.trim()) ? Number(rawRetry.trim()) : null;
  let detail = `Request failed (${res.status}).`;
  let code = `http_${res.status}`;
  try {
    const body = (await res.json()) as { detail?: unknown; error_code?: unknown };
    if (typeof body.detail === "string" && body.detail.trim()) {
      detail = body.detail;
    }
    if (typeof body.error_code === "string" && body.error_code.trim()) {
      code = body.error_code;
    }
  } catch {
    // Non-JSON response fallback cleanly handled
  }
  return new ApiError(detail, res.status, code, retryAfter);
}

export async function refreshAccessToken(): Promise<string | null> {
  if (refreshInFlight) {
    return refreshInFlight;
  }
  refreshInFlight = (async () => {
    try {
      const res = await fetch(buildApiUrl("/api/auth/refresh"), {
        method: "POST",
        credentials: "include",
        headers: {
          "Content-Type": "application/json",
          "X-Requested-With": "WarpDrive",
        },
        body: JSON.stringify({}),
      });
      if (!res.ok) {
        inMemoryAccessToken = null;
        return null;
      }
      const data = (await res.json()) as RefreshResponse;
      inMemoryAccessToken = data.access_token;
      return data.access_token;
    } catch {
      inMemoryAccessToken = null;
      return null;
    } finally {
      refreshInFlight = null;
    }
  })();
  return refreshInFlight;
}

export interface ApiRequestOptions {
  method?: "GET" | "POST" | "PATCH" | "DELETE";
  body?: unknown;
  signal?: AbortSignal;
  skipAuth?: boolean;
  retryOnUnauthorized?: boolean;
}

async function fetchWithAuth(
  path: string,
  options: ApiRequestOptions = {},
): Promise<Response> {
  const {
    method = "GET",
    body,
    signal,
    skipAuth = false,
    retryOnUnauthorized = true,
  } = options;

  const makeHeaders = (): HeadersInit => {
    const headers: Record<string, string> = {
      "X-Requested-With": "WarpDrive",
    };
    if (body !== undefined) {
      headers["Content-Type"] = "application/json";
    }
    if (!skipAuth && inMemoryAccessToken) {
      headers.Authorization = `Bearer ${inMemoryAccessToken}`;
    }
    return headers;
  };

  let res: Response;
  try {
    res = await fetch(buildApiUrl(path), {
      method,
      credentials: "include",
      headers: makeHeaders(),
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw err;
    }
    throw new ApiError(
      "Cannot connect to backend API. Check your network or backend status.",
      0,
      "network_unavailable",
    );
  }

  if (res.status === 401 && !skipAuth && retryOnUnauthorized) {
    const renewed = await refreshAccessToken();
    if (renewed) {
      return fetchWithAuth(path, {
        ...options,
        retryOnUnauthorized: false,
      });
    }
    inMemoryAccessToken = null;
    sessionExpiredHandler?.();
  }

  if (!res.ok) {
    throw await parseErrorResponse(res);
  }

  return res;
}

export async function apiRequest<T>(path: string, options: ApiRequestOptions = {}): Promise<T> {
  const res = await fetchWithAuth(path, options);
  return (await res.json()) as T;
}

export async function apiRequestBlob(
  path: string,
  options: Omit<ApiRequestOptions, "body"> = {},
): Promise<{ blob: Blob; contentType: string }> {
  const res = await fetchWithAuth(path, options);
  const contentType = res.headers.get("content-type") ?? "application/octet-stream";
  const blob = await res.blob();
  return { blob, contentType };
}

export function uploadDocumentWithProgress(
  params: { file: File; title?: string; replaceExisting?: boolean },
  onProgress?: (percent: number) => void,
): Promise<DocumentSummary> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", buildApiUrl("/api/admin/documents/upload"));
    xhr.withCredentials = true;
    if (inMemoryAccessToken) {
      xhr.setRequestHeader("Authorization", `Bearer ${inMemoryAccessToken}`);
    }

    xhr.upload.onprogress = (evt) => {
      if (evt.lengthComputable && onProgress) {
        onProgress(Math.min(100, Math.round((evt.loaded / evt.total) * 100)));
      }
    };

    xhr.onload = () => {
      let parsed: Record<string, unknown> | null = null;
      try {
        parsed = JSON.parse(xhr.responseText) as Record<string, unknown>;
      } catch {
        parsed = null;
      }
      if (xhr.status >= 200 && xhr.status < 300 && parsed) {
        resolve(parsed as unknown as DocumentSummary);
        return;
      }
      const detail =
        parsed && typeof parsed.detail === "string"
          ? parsed.detail
          : `Upload failed (HTTP ${xhr.status}).`;
      const code =
        parsed && typeof parsed.error_code === "string"
          ? parsed.error_code
          : `http_${xhr.status}`;
      reject(new ApiError(detail, xhr.status, code));
    };

    xhr.onerror = () => {
      reject(new ApiError("Network error while uploading document.", 0, "network_unavailable"));
    };

    const form = new FormData();
    form.append("file", params.file);
    if (params.title && params.title.trim()) {
      form.append("title", params.title.trim());
    }
    if (params.replaceExisting) {
      form.append("replace_existing", "true");
    }
    xhr.send(form);
  });
}
