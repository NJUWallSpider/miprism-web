export async function browserApi<T>(path: string, csrf: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set("X-CSRF-Token", csrf);
  const result = await fetch("/api/v1" + path, { ...init, headers, cache: "no-store", credentials: "same-origin" });
  if (!result.ok) {
    const content = await result.json().catch(() => null);
    throw new Error(content?.error?.message || "The request could not be completed.");
  }
  if (result.status === 204) return undefined as T;
  return result.json();
}

export function body(data: object, method = "POST"): RequestInit {
  return { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) };
}
