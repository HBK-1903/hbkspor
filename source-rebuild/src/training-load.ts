import type { TrainingSession } from './types';
import { getWeekStartKey, localDateKey, shiftLocalDate } from './training';

export interface TrainingLoadWeek {
  startDate: string;
  endDate: string;
  load: number;
  ratedSessions: number;
  eligibleSessions: number;
}

export interface TrainingLoadDay {
  date: string;
  load: number;
  ratedSessions: number;
}

export interface TrainingLoadSummary {
  weeks: TrainingLoadWeek[];
  currentWeekDays: TrainingLoadDay[];
}

/** Session RPE × duration (minutes), in arbitrary units; no estimate for legacy/unrated sessions. */
export function getSessionTrainingLoad(session: TrainingSession): number | null {
  const rpe = session.sessionRpe;
  if (session.kind === 'rest' || !Number.isFinite(session.minutes) || !Number.isInteger(session.minutes) || session.minutes <= 0 || session.minutes > 600
    || typeof rpe !== 'number' || !Number.isInteger(rpe) || rpe < 0 || rpe > 10) return null;
  return session.minutes * rpe;
}

export function getTrainingLoadSummary(sessions: TrainingSession[], today = new Date()): TrainingLoadSummary {
  const currentStart = getWeekStartKey(today);
  const currentEnd = shiftLocalDate(currentStart, 6);
  const active = sessions.filter((session) => session.kind !== 'rest' && Number.isFinite(session.minutes)
    && Number.isInteger(session.minutes) && session.minutes > 0 && session.minutes <= 600);
  const weeks: TrainingLoadWeek[] = Array.from({ length: 4 }, (_, index) => {
    const offset = index - 3;
    const startDate = shiftLocalDate(currentStart, offset * 7);
    const endDate = shiftLocalDate(startDate, 6);
    const rows = active.filter((session) => session.date >= startDate && session.date <= endDate);
    const rated = rows.map((session) => getSessionTrainingLoad(session)).filter((load): load is number => load !== null);
    return {
      startDate,
      endDate,
      load: rated.reduce((sum, load) => sum + load, 0),
      ratedSessions: rated.length,
      eligibleSessions: rows.length,
    };
  });
  const currentRows = active.filter((session) => session.date >= currentStart && session.date <= currentEnd);
  const currentWeekDays = Array.from({ length: 7 }, (_, index) => {
    const date = shiftLocalDate(currentStart, index);
    const rows = currentRows.filter((session) => session.date === date);
    const rated = rows.map((session) => getSessionTrainingLoad(session)).filter((load): load is number => load !== null);
    return { date, load: rated.reduce((sum, load) => sum + load, 0), ratedSessions: rated.length };
  });
  return { weeks, currentWeekDays };
}

export function formatLoadWeekLabel(startDate: string, endDate: string): string {
  const format = (key: string) => new Intl.DateTimeFormat('tr-TR', { day: 'numeric', month: 'short' }).format(new Date(`${key}T12:00:00`));
  return `${format(startDate)}–${format(endDate)}`;
}

export function getLocalWeekdayLabel(dateKey: string): string {
  const day = new Intl.DateTimeFormat('tr-TR', { weekday: 'short' }).format(new Date(`${dateKey}T12:00:00`));
  return day.replace('.', '');
}

export function isCurrentLocalDate(dateKey: string, today = new Date()): boolean {
  return dateKey === localDateKey(today);
}
