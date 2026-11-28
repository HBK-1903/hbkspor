import { describe, expect, it } from 'vitest';
import type { TrainingSession } from './types';
import { getSessionTrainingLoad, getTrainingLoadSummary } from './training-load';

const session = (overrides: Partial<TrainingSession>): TrainingSession => ({
  id: 's1', kind: 'pitch', title: 'Saha', minutes: 60, xp: 40, date: '2026-10-26', ...overrides,
});

describe('session RPE training-load summaries', () => {
  it('calculates session load only when a valid RPE and duration exist', () => {
    expect(getSessionTrainingLoad(session({ sessionRpe: 6 }))).toBe(360);
    expect(getSessionTrainingLoad(session({ minutes: 0, sessionRpe: 6 }))).toBeNull();
    expect(getSessionTrainingLoad(session({ sessionRpe: 11 }))).toBeNull();
    expect(getSessionTrainingLoad(session({ sessionRpe: undefined }))).toBeNull();
    expect(getSessionTrainingLoad(session({ kind: 'rest', sessionRpe: 8 }))).toBeNull();
    expect(getSessionTrainingLoad(session({ sessionRpe: 0 }))).toBe(0);
  });

  it('keeps unrated sessions visible as missing data instead of treating them as zero', () => {
    const records = [
      session({ id: 'rated', sessionRpe: 6 }),
      session({ id: 'unrated', kind: 'match', date: '2026-10-29', minutes: 90 }),
      session({ id: 'rest', kind: 'rest', date: '2026-10-28', minutes: 0, sessionRpe: 10 }),
      session({ id: 'previous', date: '2026-10-19', minutes: 30, sessionRpe: 8 }),
    ];
    const summary = getTrainingLoadSummary(records, new Date(2026, 9, 29, 12));
    expect(summary.weeks).toHaveLength(4);
    expect(summary.weeks[3]).toMatchObject({ startDate: '2026-10-26', load: 360, ratedSessions: 1, eligibleSessions: 2 });
    expect(summary.weeks[2]).toMatchObject({ startDate: '2026-10-19', load: 240, ratedSessions: 1, eligibleSessions: 1 });
    expect(summary.currentWeekDays[0]).toMatchObject({ date: '2026-10-26', load: 360, ratedSessions: 1 });
    expect(summary.currentWeekDays[3]).toMatchObject({ date: '2026-10-29', load: 0, ratedSessions: 0 });
  });
});
