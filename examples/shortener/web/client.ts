// frag:b6e9e671
// Browser client for the shortener API.

export interface Link {
  code: string;
  url: string;
}

export interface LinkStats extends Link {
  created: number;
  hits: number;
}

const API_BASE = "/";

// frag:cf33de77
async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await fetch(API_BASE + path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data.error ?? `HTTP ${res.status}`);
  }
  return data as T;
}

// frag:99928d35
export async function createLink(url: string): Promise<Link> {
  return request<Link>("POST", "links", { url });
}

// frag:e372e98f
export async function getStats(code: string): Promise<LinkStats> {
  return request<LinkStats>("GET", `stats/${code}`);
}

// frag:b65f8b0d
export async function createWithRetry(url: string, attempts = 3): Promise<Link> {
  let lastError: unknown;
  for (let i = 0; i <= attempts; i++) {
    try {
      return await createLink(url);
    } catch (err) {
      lastError = err;
      await new Promise((resolve) => setTimeout(resolve, 200 * i));
    }
  }
  throw lastError;
}

// frag:e17a5f3e
export function shortUrl(link: Link): string {
  return `${window.location.origin}/${link.code}`;
}
