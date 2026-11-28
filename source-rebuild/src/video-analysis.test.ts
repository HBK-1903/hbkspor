import { describe, expect, it } from 'vitest';
import {
  createReviewedActionAnnotationFile,
  createVideoActionAnnotationFile,
  createVideoAnalysisSetup,
  formatVideoDuration,
  isSupportedVideoFile,
  parseActionCandidateFile,
  type VideoInfo,
} from './video-analysis';

const video: VideoInfo = {
  fileName: 'mac.mp4',
  fileSizeBytes: 42_000_000,
  durationSeconds: 5_400,
  width: 1920,
  height: 1080,
};

const player = {
  timeSeconds: 12.5,
  box: { x: 0.2, y: 0.1, width: 0.08, height: 0.25 },
};

describe('video analysis setup helpers', () => {
  it('accepts common local video formats including files with missing MIME type', () => {
    expect(isSupportedVideoFile({ name: 'match.mp4', type: '' })).toBe(true);
    expect(isSupportedVideoFile({ name: 'match.webm', type: 'application/octet-stream' })).toBe(true);
    expect(isSupportedVideoFile({ name: 'match.txt', type: 'video/quicktime' })).toBe(true);
    expect(isSupportedVideoFile({ name: 'notes.txt', type: 'text/plain' })).toBe(false);
  });

  it('formats durations for short and full-match videos', () => {
    expect(formatVideoDuration(75.8)).toBe('1:15');
    expect(formatVideoDuration(3_661)).toBe('1:01:01');
    expect(formatVideoDuration(Number.NaN)).toBe('—');
  });

  it('creates a versioned local-only analysis setup without video bytes', () => {
    const setup = createVideoAnalysisSetup(video, { ...player, jerseyNumber: '10' }, ['pass', 'shot'], '2026-11-06T10:00:00.000Z');
    expect(setup).toEqual({
      schemaVersion: 1,
      createdAt: '2026-11-06T10:00:00.000Z',
      processing: 'local-computer',
      video,
      targetPlayer: { ...player, jerseyNumber: '10' },
      actions: ['pass', 'shot'],
    });
    expect(JSON.stringify(setup)).not.toContain('videoBytes');
  });

  it('rejects invalid player selection and an empty action list', () => {
    expect(() => createVideoAnalysisSetup(video, { ...player, box: { ...player.box, x: 0.95 } }, ['pass'])).toThrow('Oyuncu seçim alanı geçersiz.');
    expect(() => createVideoAnalysisSetup(video, player, [])).toThrow('En az bir geçerli aksiyon seçilmelidir.');
    expect(() => createVideoAnalysisSetup({ ...video, durationSeconds: Number.NaN }, player, ['pass'])).toThrow('Video süresi veya görüntü boyutları okunamadı.');
  });

  it('builds a manual action label file with bounded clip windows and chronological events', () => {
    const setup = createVideoAnalysisSetup(video, player, ['pass', 'shot']);
    const labels = createVideoActionAnnotationFile(setup, [
      { id: 'late', action: 'shot', timeSeconds: 50 },
      { id: 'early', action: 'pass', timeSeconds: 1 },
    ], '2026-11-06T10:00:00.000Z');
    expect(labels.events.map((event) => event.id)).toEqual(['early', 'late']);
    expect(labels.events[0]).toMatchObject({ clipStartSeconds: 0, clipEndSeconds: 2.5, source: 'manual', verified: true });
    expect(labels.events[1]).toMatchObject({ clipStartSeconds: 48.5, clipEndSeconds: 51.5, source: 'manual' });
    expect(JSON.stringify(labels)).not.toContain('videoBytes');
    expect(createVideoActionAnnotationFile(setup, [{ id: 'candidate', action: 'carry', timeSeconds: 9, source: 'automatic' }]).events[0])
      .toMatchObject({ source: 'automatic', verified: false });
  });

  it('parses only unverified candidate files for the selected local video and player', () => {
    const candidates = parseActionCandidateFile({
      schemaVersion: 1,
      status: 'review_required',
      sourceVideo: video.fileName,
      video: { frameCount: 162_000, fps: 30, width: video.width, height: video.height, durationSeconds: video.durationSeconds },
      targetPlayer: { jerseyNumber: null, referenceTimeSeconds: player.timeSeconds },
      events: [
        { action: 'shot', timeSeconds: 30, confidence: 0.83, source: 'automatic', verified: false, reviewRequired: true },
      ],
    }, video, player);
    expect(candidates).toEqual([{ id: 'shot-30000-0', action: 'shot', timeSeconds: 30, confidence: 0.83 }]);
    expect(() => parseActionCandidateFile({
      schemaVersion: 1,
      status: 'review_required',
      sourceVideo: 'other.mp4',
      video: { width: video.width, height: video.height, durationSeconds: video.durationSeconds },
      targetPlayer: { jerseyNumber: null, referenceTimeSeconds: player.timeSeconds },
      events: [],
    }, video, player)).toThrow('Aksiyon tahmini bu video/şema ile eşleşmiyor.');
    expect(() => parseActionCandidateFile({
      schemaVersion: 1,
      status: 'review_required',
      sourceVideo: video.fileName,
      video: { width: video.width, height: video.height, durationSeconds: video.durationSeconds },
      targetPlayer: { jerseyNumber: null, referenceTimeSeconds: player.timeSeconds },
      events: [{ action: 'shot', timeSeconds: 30, confidence: 0.83, verified: true, reviewRequired: true }],
    }, video, player)).toThrow('Aksiyon tahmini 1 güvenli biçimde okunamadı.');
  });

  it('keeps synthetic demo candidates visibly simulated and blocks verified export', () => {
    const setup = createVideoAnalysisSetup(video, player, ['pass', 'shot', 'carry']);
    const candidates = parseActionCandidateFile({
      schemaVersion: 1,
      status: 'review_required',
      simulation: true,
      sourceVideo: video.fileName,
      video: { width: video.width, height: video.height, durationSeconds: video.durationSeconds },
      targetPlayer: { jerseyNumber: null, referenceTimeSeconds: player.timeSeconds },
      events: [{ action: 'pass', timeSeconds: 30, confidence: 0.92, verified: false, reviewRequired: true, simulation: true }],
    }, video, player);
    expect(candidates[0].simulated).toBe(true);
    expect(() => createReviewedActionAnnotationFile(setup, candidates, { [candidates[0].id]: 'approved' }))
      .toThrow('Simülasyon adayları doğrulanmış etiket olarak dışa aktarılamaz.');
  });

  it('exports only user-approved automatic candidates as verified labels', () => {
    const setup = createVideoAnalysisSetup(video, player, ['pass', 'shot', 'carry']);
    const candidates = [
      { id: 'approved', action: 'shot' as const, timeSeconds: 30, confidence: 0.91 },
      { id: 'rejected', action: 'pass' as const, timeSeconds: 40, confidence: 0.8 },
      { id: 'pending', action: 'carry' as const, timeSeconds: 50, confidence: 0.7 },
    ];
    const labels = createReviewedActionAnnotationFile(setup, candidates, {
      approved: 'approved',
      rejected: 'rejected',
      pending: 'pending',
    }, '2026-11-06T10:00:00.000Z');
    expect(labels.events).toHaveLength(1);
    expect(labels.events[0]).toMatchObject({ id: 'approved', action: 'shot', confidence: 0.91, source: 'automatic', verified: true });
    expect(() => createReviewedActionAnnotationFile(setup, candidates, { approved: 'pending' })).toThrow('Dışa aktarmadan önce en az bir aksiyon adayını onayla.');
  });

  it('allows independent manual labels but rejects repeated ids and timestamps outside the match', () => {
    const setup = createVideoAnalysisSetup(video, player, ['pass']);
    expect(createVideoActionAnnotationFile(setup, [{ id: 'shot-label', action: 'shot', timeSeconds: 5 }]).events).toHaveLength(1);
    expect(() => createVideoActionAnnotationFile(setup, [
      { id: 'a', action: 'pass', timeSeconds: 5 },
      { id: 'a', action: 'pass', timeSeconds: 6 },
    ])).toThrow('Aksiyon etiketlerinin kimliği geçersiz veya tekrar ediyor.');
    expect(() => createVideoActionAnnotationFile(setup, [{ id: 'b', action: 'pass', timeSeconds: 5_401 }])).toThrow('Aksiyon zamanı video aralığının dışında.');
  });
});
