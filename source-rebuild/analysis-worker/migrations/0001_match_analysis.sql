CREATE TABLE IF NOT EXISTS match_analyses (
  analysis_id TEXT PRIMARY KEY,
  created_at TEXT NOT NULL,
  source_video_name TEXT NOT NULL CHECK (length(source_video_name) BETWEEN 1 AND 160),
  duration_seconds REAL NOT NULL CHECK (duration_seconds > 0 AND duration_seconds <= 43200),
  width INTEGER NOT NULL CHECK (width > 0),
  height INTEGER NOT NULL CHECK (height > 0),
  jersey_number TEXT CHECK (jersey_number IS NULL OR (length(jersey_number) BETWEEN 1 AND 3 AND jersey_number NOT GLOB '*[^0-9]*')),
  reference_time_seconds REAL NOT NULL CHECK (reference_time_seconds >= 0 AND reference_time_seconds <= duration_seconds),
  tracking_status TEXT NOT NULL CHECK (tracking_status IN ('tracked', 'tracked_with_gaps', 'reference_unresolved')),
  observations_count INTEGER NOT NULL CHECK (observations_count >= 0),
  gap_count INTEGER NOT NULL CHECK (gap_count >= 0)
);

CREATE INDEX IF NOT EXISTS idx_match_analyses_created_at ON match_analyses(created_at DESC);

CREATE TABLE IF NOT EXISTS match_analysis_events (
  event_id TEXT PRIMARY KEY,
  analysis_id TEXT NOT NULL REFERENCES match_analyses(analysis_id) ON DELETE CASCADE,
  action TEXT NOT NULL CHECK (action IN ('pass', 'shot', 'carry', 'background')),
  time_seconds REAL NOT NULL CHECK (time_seconds >= 0),
  confidence REAL CHECK (confidence IS NULL OR (confidence >= 0 AND confidence <= 1)),
  source TEXT NOT NULL CHECK (source IN ('manual', 'automatic')),
  verified INTEGER NOT NULL CHECK (verified IN (0, 1))
);

CREATE INDEX IF NOT EXISTS idx_match_analysis_events_by_match_time ON match_analysis_events(analysis_id, time_seconds);
