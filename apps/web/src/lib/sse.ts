/**
 * A small reader for server-sent events (the `text/event-stream` format), as a pure function of the text it is given.
 *
 * It is separate from the network code so it can be checked on its own: a chunk of a stream can end in the middle of a
 * line, lines may end with \n, \r\n or \r, a comment line (": ping") is only a keep-alive, and an event can have several
 * `data:` lines. Nothing here trusts the server: a line it does not understand is skipped, never thrown on.
 */
export type SseEvent = { event: string; data: string };

/** The most text kept while waiting for the end of an event, so a server that never ends one cannot fill the memory. */
export const MAX_PENDING_CHARS = 1_000_000;

export class SseParser {
  private buffer = "";
  private event = "message";
  private data: string[] = [];
  // The last piece ended with \r: a \n at the start of the next piece belongs to that line end, it is not a new line.
  private skipLf = false;

  /** Give it the next piece of text; it returns the events that are complete now. */
  push(chunk: string): SseEvent[] {
    if (this.skipLf && chunk.startsWith("\n")) chunk = chunk.slice(1);
    if (chunk.length > 0) this.skipLf = chunk.endsWith("\r");
    const out: SseEvent[] = [];
    // A \r ends a line at once, also at the very end of a piece; the \n that may follow it is skipped above.
    const lines = (this.buffer + chunk).split(/\r\n|\n|\r/);
    this.buffer = lines.pop() ?? "";
    for (const line of lines) {
      if (line === "") {
        const done = this.finish();
        if (done) out.push(done);
      } else if (!line.startsWith(":")) {
        const colon = line.indexOf(":");
        const field = colon === -1 ? line : line.slice(0, colon);
        let value = colon === -1 ? "" : line.slice(colon + 1);
        if (value.startsWith(" ")) value = value.slice(1);
        if (field === "event") this.event = value || "message";
        else if (field === "data") this.data.push(value);
        // `id`, `retry` and anything else are not used here.
      }
    }
    if (this.buffer.length > MAX_PENDING_CHARS || this.data.reduce((n, d) => n + d.length, 0) > MAX_PENDING_CHARS) {
      throw new Error("The server sent an event that is too big.");
    }
    return out;
  }

  /** The stream ended. An event that was never closed with a blank line is dropped: it may be cut in the middle. */
  end(): void {
    this.buffer = "";
    this.event = "message";
    this.data = [];
    this.skipLf = false;
  }

  private finish(): SseEvent | null {
    const event = { event: this.event, data: this.data.join("\n") };
    const had = this.data.length > 0;
    this.event = "message";
    this.data = [];
    return had ? event : null;
  }
}
