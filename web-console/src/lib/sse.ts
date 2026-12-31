export interface SseEvent {
  event: string;
  data: string;
}

export function createSseParser(): (chunk: string) => SseEvent[] {
  let buffer = "";
  return (chunk: string) => {
    buffer += chunk;
    const events: SseEvent[] = [];
    const separator = /\r?\n\r?\n/;
    let match = separator.exec(buffer);
    while (match) {
      const block = buffer.slice(0, match.index);
      buffer = buffer.slice(match.index + match[0].length);
      let eventName = "message";
      const dataLines: string[] = [];
      for (const line of block.split(/\r?\n/)) {
        if (!line || line.startsWith(":")) continue;
        const colon = line.indexOf(":");
        const field = colon === -1 ? line : line.slice(0, colon);
        let value = colon === -1 ? "" : line.slice(colon + 1);
        if (value.startsWith(" ")) value = value.slice(1);
        if (field === "event") eventName = value || "message";
        else if (field === "data") dataLines.push(value);
      }
      if (dataLines.length > 0) events.push({ event: eventName, data: dataLines.join("\n") });
      match = separator.exec(buffer);
    }
    return events;
  };
}

export interface SseStreamOptions {
  headers: Record<string, string>;
  signal: AbortSignal;
  onEvent: (event: SseEvent) => void;
}

export async function openSseStream(url: string, options: SseStreamOptions): Promise<void> {
  const resp = await fetch(url, {
    method: "GET",
    headers: options.headers,
    cache: "no-store",
    signal: options.signal,
  });
  if (!resp.ok) {
    let message = `请求失败 (${resp.status})`;
    try {
      const body = await resp.json();
      if (body?.detail) message = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      /* non-json error body */
    }
    const error = new Error(message) as Error & { status?: number };
    error.status = resp.status;
    throw error;
  }
  if (!resp.body) throw new Error("浏览器不支持流式响应");
  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  const parse = createSseParser();
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      if (value && value.length > 0) {
        for (const event of parse(decoder.decode(value, { stream: true }))) options.onEvent(event);
      }
    }
    const tail = decoder.decode();
    if (tail) {
      for (const event of parse(tail)) options.onEvent(event);
    }
  } finally {
    reader.releaseLock();
  }
}
