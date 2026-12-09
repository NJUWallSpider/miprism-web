import { cookies } from "next/headers";
import { notFound } from "next/navigation";

export class ApiError extends Error {
  constructor(readonly status: number, message: string) {
    super(message);
  }
}

export async function api<T>(path: string, authenticated = false): Promise<T> {
  const url = (process.env.INTERNAL_API_URL || "http://127.0.0.1:18081") + "/api/v1" + path;
  const headers = authenticated ? { Cookie: (await cookies()).toString() } : undefined;
  const response = await fetch(url, { cache: "no-store", headers });
  if (!response.ok) {
    const message = await response.json().then((value) => value.error?.message).catch(() => undefined);
    throw new ApiError(response.status, message || "The request could not be completed.");
  }
  return response.json() as Promise<T>;
}

export async function detail<T>(path: string): Promise<T> {
  try {
    return await api<T>(path);
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) notFound();
    throw error;
  }
}
