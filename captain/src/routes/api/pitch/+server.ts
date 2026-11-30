import { json } from '@sveltejs/kit';
import { getController } from '$lib/server/runtime';
import type { RequestHandler } from './$types';

export const GET: RequestHandler = async ({ request }) => {
  const config = getController()?.config;
  if (!config) return json({ error: 'Config not loaded' }, { status: 503 });

  const rawUrl = config.pitchMicFeederConfig.url.trim();
  if (!rawUrl) return json({ error: 'Pitch mic feeder URL missing' }, { status: 503 });

  let target: URL;
  try {
    target = new URL(rawUrl);
  } catch {
    return json({ error: 'Pitch mic feeder URL invalid' }, { status: 503 });
  }
  if (target.protocol !== 'http:' && target.protocol !== 'https:') {
    return json({ error: 'Pitch mic feeder URL invalid' }, { status: 503 });
  }

  try {
    const upstream = await fetch(target, {
      headers: { accept: 'application/x-ndjson' },
      redirect: 'error',
      signal: request.signal
    });
    if (!upstream.ok || !upstream.body) {
      return json({ error: 'Pitch mic feeder unavailable' }, { status: 502 });
    }

    return new Response(upstream.body, {
      headers: {
        'Content-Type': 'application/x-ndjson',
        'Cache-Control': 'no-store'
      }
    });
  } catch {
    return json({ error: 'Pitch mic feeder unavailable' }, { status: 502 });
  }
};
