import { json } from '@sveltejs/kit';
import { readFileSync, existsSync } from 'fs';
import { join } from 'path';
import { parse } from 'yaml';
import type { StartingSoonConfig } from '$lib/config';
import type { RequestHandler } from './$types';

const CONFIG_PATH = join(process.cwd(), 'config.yml');
const fallback: StartingSoonConfig = { images: [], festivities: 'none' };

export const GET: RequestHandler = async () => {
  if (!existsSync(CONFIG_PATH)) return json(fallback);
  try {
    const raw = readFileSync(CONFIG_PATH, 'utf-8');
    const config = parse(raw);
    return json({
      images: config.startingSoonConfig?.images ?? fallback.images,
      festivities: config.startingSoonConfig?.festivities ?? fallback.festivities
    });
  } catch {
    return json(fallback);
  }
};
