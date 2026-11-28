interface D1Result<T> { results?: T[]; success?: boolean; }
interface D1Statement {
  bind(...values: unknown[]): D1Statement;
  first<T>(): Promise<T | null>;
  all<T>(): Promise<D1Result<T>>;
  run(): Promise<unknown>;
}
interface D1Database {
  prepare(query: string): D1Statement;
  batch(statements: D1Statement[]): Promise<unknown[]>;
}
interface Env {
  DB: D1Database;
  ANALYSIS_API_TOKEN: string;
  ALLOWED_ORIGINS?: string;
}
interface EventInput {
  action: 'pass' | 'shot' | 'carry' | 'background';
  timeSeconds: number;
  confidence: number | null;
  source: 'manual' | 'automatic';
  verified: boolean;
}
interface AnalysisInput {
  sourceVideoName: string;
  durationSeconds: number;
  width: number;
  height: number;
  jerseyNumber: string | null;
  referenceTimeSeconds: number;
  trackingStatus: 'tracked' | 'tracked_with_gaps' | 'reference_unresolved';
  observationsCount: number;
  gapCount: number;
  events: EventInput[];
}

const MAX_BODY_BYTES = 256_000;
const MAX_EVENTS = 50;
const ACTIONS = new Set(['pass', 'shot', 'carry', 'background']);
const STATUSES = new Set(['tracked', 'tracked_with_gaps', 'reference_unresolved']);
const INPUT_KEYS = new Set([
  'sourceVideoName', 'durationSeconds', 'width', 'height', 'jerseyNumber',
  'referenceTimeSeconds', 'trackingStatus', 'observationsCount', 'gapCount', 'events',
]);

const json = (body: unknown, status = 200, extraHeaders: HeadersInit = {}) => new Response(JSON.stringify(body), {
  status,
  headers: { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store', ...extraHeaders },
});

const parseOrigins = (env: Env) => new Set((env.ALLOWED_ORIGINS ?? '').split(',').map((item) => item.trim()).filter(Boolean));
const originHeaders = (origin: string | null, env: Env): HeadersInit => {
  if (!origin || !parseOrigins(env).has(origin)) return {};
  return {
    'Access-Control-Allow-Origin': origin,
    'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
    'Access-Control-Allow-Headers': 'Authorization, Content-Type',
    'Access-Control-Max-Age': '600',
    Vary: 'Origin',
  };
};

function constantTimeEqual(left: string, right: string): boolean {
  if (left.length !== right.length) return false;
  let diff = 0;
  for (let index = 0; index < left.length; index += 1) diff |= left.charCodeAt(index) ^ right.charCodeAt(index);
  return diff === 0;
}

function authorized(request: Request, env: Env): boolean {
  if (!env.ANALYSIS_API_TOKEN || env.ANALYSIS_API_TOKEN.length < 32) return false;
  const header = request.headers.get('Authorization') ?? '';
  const prefix = 'Bearer ';
  if (!header.startsWith(prefix)) return false;
  return constantTimeEqual(header.slice(prefix.length), env.ANALYSIS_API_TOKEN);
}

async function readLimitedBody(request: Request, maxBytes: number): Promise<string | null> {
  if (!request.body) return '';
  const reader = request.body.getReader();
  const chunks: Uint8Array[] = [];
  let totalBytes = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      totalBytes += value.byteLength;
      if (totalBytes > maxBytes) {
        await reader.cancel();
        return null;
      }
      chunks.push(value);
    }
  } finally {
    reader.releaseLock();
  }
  const joined = new Uint8Array(totalBytes);
  let offset = 0;
  for (const chunk of chunks) { joined.set(chunk, offset); offset += chunk.byteLength; }
  return new TextDecoder().decode(joined);
}

function finiteNumber(value: unknown, minimum: number, maximum: number): value is number {
  return typeof value === 'number' && Number.isFinite(value) && value >= minimum && value <= maximum;
}

function safeVideoName(value: unknown): value is string {
  return typeof value === 'string' && value.length > 0 && value.length <= 160 && !/[\\/\u0000-\u001f]/.test(value);
}

function validateInput(value: unknown): value is AnalysisInput {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return false;
  const input = value as Record<string, unknown>;
  if (Object.keys(input).some((key) => !INPUT_KEYS.has(key))) return false;
  if (!safeVideoName(input.sourceVideoName)) return false;
  if (!finiteNumber(input.durationSeconds, 0.01, 12 * 60 * 60)) return false;
  if (!finiteNumber(input.width, 1, 20000) || !Number.isInteger(input.width)) return false;
  if (!finiteNumber(input.height, 1, 20000) || !Number.isInteger(input.height)) return false;
  if (input.jerseyNumber !== null && (typeof input.jerseyNumber !== 'string' || !/^\d{1,3}$/.test(input.jerseyNumber))) return false;
  if (!finiteNumber(input.referenceTimeSeconds, 0, input.durationSeconds)) return false;
  if (typeof input.trackingStatus !== 'string' || !STATUSES.has(input.trackingStatus)) return false;
  if (!finiteNumber(input.observationsCount, 0, 1_000_000) || !Number.isInteger(input.observationsCount)) return false;
  if (!finiteNumber(input.gapCount, 0, 100_000) || !Number.isInteger(input.gapCount)) return false;
  if (!Array.isArray(input.events) || input.events.length > MAX_EVENTS) return false;
  return input.events.every((item) => {
    if (!item || typeof item !== 'object' || Array.isArray(item)) return false;
    const event = item as Record<string, unknown>;
    if (Object.keys(event).some((key) => !['action', 'timeSeconds', 'confidence', 'source', 'verified'].includes(key))) return false;
    if (typeof event.action !== 'string' || !ACTIONS.has(event.action)) return false;
    if (!finiteNumber(event.timeSeconds, 0, input.durationSeconds as number)) return false;
    if (event.confidence !== null && !finiteNumber(event.confidence, 0, 1)) return false;
    if (event.source !== 'manual' && event.source !== 'automatic') return false;
    return typeof event.verified === 'boolean';
  });
}

function withCors(response: Response, headers: HeadersInit): Response {
  const combined = new Headers(response.headers);
  new Headers(headers).forEach((value, key) => combined.set(key, value));
  return new Response(response.body, { status: response.status, statusText: response.statusText, headers: combined });
}

async function handleFetch(request: Request, env: Env): Promise<Response> {
  const url = new URL(request.url);
  const origin = request.headers.get('Origin');
  const cors = originHeaders(origin, env);
  if (origin && !parseOrigins(env).has(origin)) return json({ error: 'Origin not allowed' }, 403);
  if (request.method === 'OPTIONS') return new Response(null, { status: 204, headers: cors });
  if (url.pathname === '/health' && request.method === 'GET') return json({ ok: true, service: 'local-match-analysis-results' });
  if (!url.pathname.startsWith('/api/analyses')) return json({ error: 'Not found' }, 404);
  if (!authorized(request, env)) return json({ error: 'Unauthorized' }, 401);

  if (url.pathname === '/api/analyses' && request.method === 'POST') {
    const contentType = request.headers.get('Content-Type') ?? '';
    if (!contentType.toLowerCase().includes('application/json')) return json({ error: 'Content-Type must be application/json' }, 415);
    const declaredSize = Number(request.headers.get('Content-Length') ?? 0);
    if (declaredSize > MAX_BODY_BYTES) return json({ error: 'Request is too large' }, 413);
    const text = await readLimitedBody(request, MAX_BODY_BYTES);
    if (text === null) return json({ error: 'Request is too large' }, 413);
    let parsed: unknown;
    try { parsed = JSON.parse(text); } catch { return json({ error: 'Invalid JSON' }, 400); }
    if (!validateInput(parsed)) return json({ error: 'Invalid analysis payload; raw video, images, embeddings, and track-frame arrays are not accepted.' }, 400);

    const input = parsed;
    const analysisId = crypto.randomUUID();
    const createdAt = new Date().toISOString();
    const statements: D1Statement[] = [env.DB.prepare(`INSERT INTO match_analyses
      (analysis_id, created_at, source_video_name, duration_seconds, width, height, jersey_number,
       reference_time_seconds, tracking_status, observations_count, gap_count)
      VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`)
      .bind(analysisId, createdAt, input.sourceVideoName, input.durationSeconds, input.width, input.height,
        input.jerseyNumber, input.referenceTimeSeconds, input.trackingStatus, input.observationsCount, input.gapCount)];
    for (const event of input.events) {
      statements.push(env.DB.prepare(`INSERT INTO match_analysis_events
        (event_id, analysis_id, action, time_seconds, confidence, source, verified)
        VALUES (?, ?, ?, ?, ?, ?, ?)`)
        .bind(crypto.randomUUID(), analysisId, event.action, event.timeSeconds, event.confidence, event.source, event.verified ? 1 : 0));
    }
    try {
      await env.DB.batch(statements);
      return json({ analysisId, createdAt, storedEvents: input.events.length }, 201);
    } catch {
      return json({ error: 'Could not store analysis results' }, 500);
    }
  }

  if (url.pathname === '/api/analyses' && request.method === 'GET') {
    const rawLimit = Number(url.searchParams.get('limit') ?? '20');
    const limit = Number.isFinite(rawLimit) ? Math.max(1, Math.min(50, Math.floor(rawLimit))) : 20;
    try {
      const result = await env.DB.prepare(`SELECT analysis_id, created_at, source_video_name, duration_seconds,
        width, height, jersey_number, reference_time_seconds, tracking_status, observations_count, gap_count
        FROM match_analyses ORDER BY created_at DESC LIMIT ?`).bind(limit).all<Record<string, unknown>>();
      return json({ analyses: result.results ?? [] });
    } catch {
      return json({ error: 'Could not read analysis results' }, 500);
    }
  }

  const match = url.pathname.match(/^\/api\/analyses\/([0-9a-f-]{36})$/i);
  if (match && request.method === 'GET') {
    const analysisId = match[1];
    try {
      const analysis = await env.DB.prepare(`SELECT analysis_id, created_at, source_video_name, duration_seconds,
        width, height, jersey_number, reference_time_seconds, tracking_status, observations_count, gap_count
        FROM match_analyses WHERE analysis_id = ?`).bind(analysisId).first<Record<string, unknown>>();
      if (!analysis) return json({ error: 'Analysis not found' }, 404);
      const events = await env.DB.prepare(`SELECT event_id, action, time_seconds, confidence, source, verified
        FROM match_analysis_events WHERE analysis_id = ? ORDER BY time_seconds ASC`).bind(analysisId).all<Record<string, unknown>>();
      return json({ analysis, events: events.results ?? [] });
    } catch {
      return json({ error: 'Could not read analysis results' }, 500);
    }
  }
  return json({ error: 'Not found' }, 404);
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    try {
      return withCors(await handleFetch(request, env), originHeaders(request.headers.get('Origin'), env));
    } catch {
      return json({ error: 'Unexpected analysis API error' }, 500);
    }
  },
};
