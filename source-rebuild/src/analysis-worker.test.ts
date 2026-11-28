import { describe, expect, it } from 'vitest';
import worker from '../analysis-worker/src/worker';

class FakeStatement {
  private values: unknown[] = [];
  constructor(private sql: string, private db: FakeD1) {}
  bind(...values: unknown[]) { this.values = values; return this; }
  async first<T>() {
    if (this.sql.includes('FROM match_analyses WHERE analysis_id')) return (this.db.analyses.get(String(this.values[0])) ?? null) as T | null;
    return null;
  }
  async all<T>() {
    if (this.sql.includes('FROM match_analysis_events WHERE analysis_id')) {
      return { results: [...this.db.events.values()].filter((event) => event.analysis_id === this.values[0]) as T[] };
    }
    if (this.sql.includes('FROM match_analyses ORDER BY')) return { results: [...this.db.analyses.values()].slice(0, Number(this.values[0])) as T[] };
    return { results: [] as T[] };
  }
  async run() {
    const v = this.values;
    if (this.sql.startsWith('INSERT INTO match_analyses')) {
      this.db.analyses.set(String(v[0]), {
        analysis_id: v[0], created_at: v[1], source_video_name: v[2], duration_seconds: v[3], width: v[4], height: v[5],
        jersey_number: v[6], reference_time_seconds: v[7], tracking_status: v[8], observations_count: v[9], gap_count: v[10],
      });
    }
    if (this.sql.startsWith('INSERT INTO match_analysis_events')) {
      this.db.events.set(String(v[0]), {
        event_id: v[0], analysis_id: v[1], action: v[2], time_seconds: v[3], confidence: v[4], source: v[5], verified: v[6],
      });
    }
    return {};
  }
}

class FakeD1 {
  analyses = new Map<string, Record<string, unknown>>();
  events = new Map<string, Record<string, unknown>>();
  prepare(sql: string) { return new FakeStatement(sql, this); }
  async batch(statements: FakeStatement[]) { for (const statement of statements) await statement.run(); return []; }
}

const origin = 'https://hbkspor.example';
const apiToken = 'x'.repeat(48);
const env = () => ({ DB: new FakeD1(), ANALYSIS_API_TOKEN: apiToken, ALLOWED_ORIGINS: origin });
const validPayload = {
  sourceVideoName: 'match.mp4', durationSeconds: 3600, width: 1920, height: 1080,
  jerseyNumber: '10', referenceTimeSeconds: 12.5, trackingStatus: 'tracked_with_gaps',
  observationsCount: 900, gapCount: 2,
  events: [{ action: 'pass', timeSeconds: 42.25, confidence: null, source: 'manual', verified: true }],
};
const request = (path: string, method: string, body?: unknown, token?: string, requestOrigin = origin) => new Request(`https://analysis-worker.test${path}`, {
  method,
  headers: {
    Origin: requestOrigin,
    ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
  },
  ...(body !== undefined ? { body: typeof body === 'string' ? body : JSON.stringify(body) } : {}),
});

const responseJson = (response: Response) => response.json() as Promise<Record<string, unknown>>;

describe('analysis Worker API', () => {
  it('requires the secret token and allowlisted browser origin', async () => {
    const bindings = env();
    const noToken = await worker.fetch(request('/api/analyses', 'POST', validPayload), bindings as never);
    expect(noToken.status).toBe(401);
    const wrongOrigin = await worker.fetch(request('/health', 'GET', undefined, undefined, 'https://evil.example'), bindings as never);
    expect(wrongOrigin.status).toBe(403);
  });

  it('stores only compact analysis summaries and action labels', async () => {
    const bindings = env();
    const response = await worker.fetch(request('/api/analyses', 'POST', validPayload, apiToken), bindings as never);
    const result = await responseJson(response);
    expect(response.status).toBe(201);
    expect(result.storedEvents).toBe(1);
    expect(bindings.DB.analyses.size).toBe(1);
    expect(bindings.DB.events.size).toBe(1);
    expect(response.headers.get('Access-Control-Allow-Origin')).toBe(origin);
  });

  it('rejects raw media, frame arrays, unknown fields, and oversized bodies', async () => {
    const bindings = env();
    const withVideo = { ...validPayload, videoBase64: 'not-accepted' };
    const invalid = await worker.fetch(request('/api/analyses', 'POST', withVideo, apiToken), bindings as never);
    expect(invalid.status).toBe(400);
    expect((await responseJson(invalid)).error).toContain('raw video');
    const tooLarge = await worker.fetch(request('/api/analyses', 'POST', ' '.repeat(256_001), apiToken), bindings as never);
    expect(tooLarge.status).toBe(413);
    expect(bindings.DB.analyses.size).toBe(0);
  });

  it('validates action types, timestamps, and payload limits', async () => {
    const bindings = env();
    const invalidAction = { ...validPayload, events: [{ ...validPayload.events[0], action: 'tackle' }] };
    expect((await worker.fetch(request('/api/analyses', 'POST', invalidAction, apiToken), bindings as never)).status).toBe(400);
    const tooMany = { ...validPayload, events: Array.from({ length: 301 }, () => validPayload.events[0]) };
    expect((await worker.fetch(request('/api/analyses', 'POST', tooMany, apiToken), bindings as never)).status).toBe(400);
    expect(bindings.DB.analyses.size).toBe(0);
  });

  it('returns stored summaries only to authenticated callers', async () => {
    const bindings = env();
    await worker.fetch(request('/api/analyses', 'POST', validPayload, apiToken), bindings as never);
    const list = await worker.fetch(request('/api/analyses?limit=10', 'GET', undefined, apiToken), bindings as never);
    expect(list.status).toBe(200);
    expect((await responseJson(list)).analyses).toHaveLength(1);
    const unauthorized = await worker.fetch(request('/api/analyses?limit=10', 'GET'), bindings as never);
    expect(unauthorized.status).toBe(401);
  });
});
