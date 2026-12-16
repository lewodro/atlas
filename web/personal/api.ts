export class ApiError extends Error {
  constructor(
    message: string,
    public status: number,
  ) {
    super(message);
  }
}
export async function api<T = Record<string, never>>(
  path: string,
  method = "GET",
  body?: unknown,
  signal?: AbortSignal,
): Promise<T> {
  const response = await fetch(`/api/personal/${path}`, {
    method,
    credentials: "same-origin",
    headers: method === "GET" ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
    signal,
  });
  const result = await response.json();
  if (!response.ok)
    throw new ApiError(
      result.error || "Atlas could not complete that request.",
      response.status,
    );
  return result as T;
}
export async function stream(
  body: unknown,
  signal: AbortSignal,
  onEvent: (event: string, data: Record<string, unknown>) => void,
) {
  const response = await fetch("/api/personal/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  if (!response.ok) {
    const r = await response.json();
    throw new ApiError(
      r.error || "Could not start this response.",
      response.status,
    );
  }
  const reader = response.body?.getReader();
  if (!reader) throw new Error("This browser cannot read streaming responses.");
  const decoder = new TextDecoder();
  let buffer = "",
    done = false;
  try {
    while (true) {
      const next = await reader.read();
      if (next.done) break;
      buffer += decoder
        .decode(next.value, { stream: true })
        .replace(/\r\n/g, "\n");
      let boundary;
      while ((boundary = buffer.indexOf("\n\n")) >= 0) {
        const frame = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        const name = frame.match(/^event: (.+)$/m)?.[1];
        const raw = frame
          .split("\n")
          .filter((l) => l.startsWith("data: "))
          .map((l) => l.slice(6))
          .join("\n");
        if (name && raw) {
          onEvent(name, JSON.parse(raw));
          if (name === "done") done = true;
        }
      }
    }
    if (!done)
      throw new Error(
        "The connection ended before the response finished. You can retry your message.",
      );
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
export function download(data: unknown, name: string) {
  const url = URL.createObjectURL(
    new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }),
  );
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
