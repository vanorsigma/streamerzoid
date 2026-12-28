import { readdirSync, unlinkSync } from 'node:fs';
import { join } from 'node:path';

const MAX_LOG_FILES = 5;

export function pruneOldLogs(dir: string, current: string): void {
  let entries: string[];
  try {
    entries = readdirSync(dir);
  } catch (err) {
    console.warn('logPrune: failed to read log dir', dir, err);
    return;
  }
  const candidates = entries.filter((f) => f.endsWith('.log') && f !== current).sort();
  for (const f of candidates.slice(0, -(MAX_LOG_FILES - 1))) {
    try {
      unlinkSync(join(dir, f));
    } catch (err) {
      console.warn('logPrune: failed to delete log file', f, err);
    }
  }
}
