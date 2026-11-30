export const PITCH_MIC_FEEDER_DEFAULT_URL = 'http://127.0.0.1:3000/pitch';

const RECONNECT_MS = 2000;
const MAX_RECONNECT_MS = 30_000;
const MAX_LINE = 4096;

export interface PitchChunk {
  values: number[];
  rest: string;
}

export function parsePitchChunk(buffer: string): PitchChunk {
  const lines = buffer.split('\n');
  const rest = lines.pop() ?? '';
  const values: number[] = [];
  for (const line of lines) {
    const value = Number(line.trim());
    if (Number.isFinite(value) && value > 0) values.push(value);
  }
  return { values, rest };
}

export async function streamPitch(
  url: string,
  onPitch: (hz: number) => void,
  signal?: AbortSignal
): Promise<void> {
  let delay = RECONNECT_MS;
  let failing = false;

  while (!signal?.aborted) {
    let reader: ReadableStreamDefaultReader<Uint8Array> | undefined;
    try {
      const response = await fetch(url, { signal, cache: 'no-store' });
      if (!response.ok || !response.body) throw new Error(`pitch stream HTTP ${response.status}`);

      reader = response.body.getReader();
      failing = false;
      delay = RECONNECT_MS;
      const decoder = new TextDecoder();
      let buffer = '';

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        const parsed = parsePitchChunk(buffer + decoder.decode(value, { stream: true }));
        buffer = parsed.rest.slice(-MAX_LINE);
        for (const hz of parsed.values) onPitch(hz);
      }
    } catch (e) {
      if (signal?.aborted) return;
      if (!failing) {
        console.warn('[pitch] stream failed', e);
        failing = true;
      }
      delay = Math.min(delay * 2, MAX_RECONNECT_MS);
    } finally {
      await reader?.cancel().catch(() => {});
    }
    if (signal?.aborted) return;
    await new Promise((resolve) => setTimeout(resolve, delay));
  }
}
