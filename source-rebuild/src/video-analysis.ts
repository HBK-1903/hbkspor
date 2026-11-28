export const VIDEO_ACTIONS = [
  { id: 'pass', label: 'Pas' },
  { id: 'shot', label: 'Şut' },
  { id: 'carry', label: 'Top sürme' },
] as const;

export type VideoAction = (typeof VIDEO_ACTIONS)[number]['id'];
export type AnnotationAction = VideoAction | 'background';
export const ANNOTATION_ACTIONS: Array<{ id: AnnotationAction; label: string }> = [
  ...VIDEO_ACTIONS,
  { id: 'background', label: 'Aksiyon yok / arka plan' },
];

export interface VideoInfo {
  fileName: string;
  fileSizeBytes: number;
  durationSeconds: number;
  width: number;
  height: number;
}

export interface NormalizedPlayerBox {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface PlayerReference {
  timeSeconds: number;
  box: NormalizedPlayerBox;
  jerseyNumber?: string;
}

export interface VideoAnalysisSetup {
  schemaVersion: 1;
  createdAt: string;
  processing: 'local-computer';
  video: VideoInfo;
  targetPlayer: PlayerReference;
  actions: VideoAction[];
}

export interface ActionAnnotation {
  id: string;
  action: AnnotationAction;
  timeSeconds: number;
  confidence?: number;
  source?: 'manual' | 'automatic';
  verified?: boolean;
}

export interface VideoActionAnnotationFile {
  schemaVersion: 1;
  createdAt: string;
  processing: 'local-computer';
  sourceVideo: VideoInfo;
  targetPlayer: PlayerReference;
  events: Array<ActionAnnotation & { clipStartSeconds: number; clipEndSeconds: number; source: 'manual' | 'automatic'; verified: boolean }>;
}

export interface ActionCandidate {
  id: string;
  action: VideoAction;
  timeSeconds: number;
  confidence: number;
  simulated?: boolean;
}

const VIDEO_EXTENSIONS = new Set(['.mp4', '.webm', '.mov', '.m4v', '.ogv']);

export function isSupportedVideoFile(file: Pick<File, 'name' | 'type'>): boolean {
  if (file.type.startsWith('video/')) return true;
  const extension = file.name.slice(file.name.lastIndexOf('.')).toLowerCase();
  return VIDEO_EXTENSIONS.has(extension);
}

export function formatVideoDuration(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return '—';
  const total = Math.floor(seconds);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const remainder = total % 60;
  return hours > 0
    ? `${hours}:${String(minutes).padStart(2, '0')}:${String(remainder).padStart(2, '0')}`
    : `${minutes}:${String(remainder).padStart(2, '0')}`;
}

export function createVideoAnalysisSetup(
  video: VideoInfo,
  targetPlayer: PlayerReference,
  actions: VideoAction[],
  createdAt = new Date().toISOString(),
): VideoAnalysisSetup {
  if (!video.fileName.trim() || !Number.isFinite(video.fileSizeBytes) || video.fileSizeBytes < 0) {
    throw new Error('Video dosyası bilgileri geçersiz.');
  }
  if (!Number.isFinite(video.durationSeconds) || video.durationSeconds <= 0 || video.width <= 0 || video.height <= 0) {
    throw new Error('Video süresi veya görüntü boyutları okunamadı.');
  }
  if (!Number.isFinite(targetPlayer.timeSeconds) || targetPlayer.timeSeconds < 0 || targetPlayer.timeSeconds > video.durationSeconds) {
    throw new Error('Oyuncu referans zamanı video aralığının dışında.');
  }
  const { x, y, width, height } = targetPlayer.box;
  if (![x, y, width, height].every(Number.isFinite) || x < 0 || y < 0 || width <= 0 || height <= 0 || x + width > 1 || y + height > 1) {
    throw new Error('Oyuncu seçim alanı geçersiz.');
  }
  const selectedActions = [...new Set(actions)];
  if (!selectedActions.length || selectedActions.some((action) => !VIDEO_ACTIONS.some((supported) => supported.id === action))) {
    throw new Error('En az bir geçerli aksiyon seçilmelidir.');
  }
  const jerseyNumber = targetPlayer.jerseyNumber?.trim();

  return {
    schemaVersion: 1,
    createdAt,
    processing: 'local-computer',
    video: { ...video },
    targetPlayer: {
      timeSeconds: targetPlayer.timeSeconds,
      box: { ...targetPlayer.box },
      ...(jerseyNumber ? { jerseyNumber } : {}),
    },
    actions: selectedActions,
  };
}

export function createVideoActionAnnotationFile(
  setup: VideoAnalysisSetup,
  annotations: ActionAnnotation[],
  createdAt = new Date().toISOString(),
): VideoActionAnnotationFile {
  const ids = new Set<string>();
  const events = annotations.map((annotation) => {
    if (!annotation.id.trim() || ids.has(annotation.id)) throw new Error('Aksiyon etiketlerinin kimliği geçersiz veya tekrar ediyor.');
    ids.add(annotation.id);
    if (!ANNOTATION_ACTIONS.some((supported) => supported.id === annotation.action)) throw new Error('Etiketlenen aksiyon bu sürümde desteklenmiyor.');
    if (!Number.isFinite(annotation.timeSeconds) || annotation.timeSeconds < 0 || annotation.timeSeconds > setup.video.durationSeconds) {
      throw new Error('Aksiyon zamanı video aralığının dışında.');
    }
    if (annotation.confidence !== undefined && (!Number.isFinite(annotation.confidence) || annotation.confidence < 0 || annotation.confidence > 1)) {
      throw new Error('Aksiyon güven değeri geçersiz.');
    }
    const source = annotation.source ?? 'manual';
    if (source !== 'manual' && source !== 'automatic') throw new Error('Aksiyon etiketinin kaynağı geçersiz.');
    return {
      ...annotation,
      clipStartSeconds: Math.max(0, annotation.timeSeconds - 1.5),
      clipEndSeconds: Math.min(setup.video.durationSeconds, annotation.timeSeconds + 1.5),
      source,
      verified: annotation.verified ?? (source === 'manual'),
    };
  }).sort((left, right) => left.timeSeconds - right.timeSeconds);

  return {
    schemaVersion: 1,
    createdAt,
    processing: 'local-computer',
    sourceVideo: { ...setup.video },
    targetPlayer: { ...setup.targetPlayer, box: { ...setup.targetPlayer.box } },
    events,
  };
}

export function createReviewedActionAnnotationFile(
  setup: VideoAnalysisSetup,
  candidates: ActionCandidate[],
  decisions: Record<string, 'pending' | 'approved' | 'rejected'>,
  createdAt = new Date().toISOString(),
): VideoActionAnnotationFile {
  const selected = candidates.filter((candidate) => decisions[candidate.id] === 'approved');
  const approved = selected.filter((candidate) => candidate.simulated !== true);
  if (approved.length === 0) {
    throw new Error(selected.length
      ? 'Simülasyon adayları doğrulanmış etiket olarak dışa aktarılamaz.'
      : 'Dışa aktarmadan önce en az bir aksiyon adayını onayla.');
  }
  return createVideoActionAnnotationFile(setup, approved.map((candidate) => ({
    id: candidate.id,
    action: candidate.action,
    timeSeconds: candidate.timeSeconds,
    confidence: candidate.confidence,
    source: 'automatic',
    verified: true,
  })), createdAt);
}

export function parseActionCandidateFile(
  value: unknown,
  expectedVideo: VideoInfo,
  expectedTarget: PlayerReference,
): ActionCandidate[] {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('Aksiyon tahmin dosyası geçersiz.');
  const result = value as Record<string, unknown>;
  const video = result.video;
  const target = result.targetPlayer;
  if (result.schemaVersion !== 1 || result.status !== 'review_required' || result.sourceVideo !== expectedVideo.fileName
    || !video || typeof video !== 'object' || Array.isArray(video)
    || !target || typeof target !== 'object' || Array.isArray(target)) {
    throw new Error('Aksiyon tahmini bu video/şema ile eşleşmiyor.');
  }
  const actualVideo = video as Record<string, unknown>;
  const actualTarget = target as Record<string, unknown>;
  const actualJersey = actualTarget.jerseyNumber == null ? undefined : String(actualTarget.jerseyNumber).trim();
  const expectedJersey = expectedTarget.jerseyNumber?.trim() || undefined;
  if (actualVideo.width !== expectedVideo.width || actualVideo.height !== expectedVideo.height
    || typeof actualVideo.durationSeconds !== 'number' || Math.abs(actualVideo.durationSeconds - expectedVideo.durationSeconds) > Math.max(1, expectedVideo.durationSeconds * 0.01)
    || actualJersey !== expectedJersey
    || typeof actualTarget.referenceTimeSeconds !== 'number' || Math.abs(actualTarget.referenceTimeSeconds - expectedTarget.timeSeconds) > 1) {
    throw new Error('Tahmin dosyasındaki video veya hedef oyuncu bilgileri uyuşmuyor.');
  }
  if (!Array.isArray(result.events) || result.events.length > 5000) throw new Error('Aksiyon tahmin sayısı geçersiz.');
  return result.events.map((item, index) => {
    if (!item || typeof item !== 'object' || Array.isArray(item)) throw new Error('Aksiyon tahmin kaydı geçersiz.');
    const event = item as Record<string, unknown>;
    if (!VIDEO_ACTIONS.some((action) => action.id === event.action)
      || typeof event.timeSeconds !== 'number' || !Number.isFinite(event.timeSeconds) || event.timeSeconds < 0 || event.timeSeconds > expectedVideo.durationSeconds
      || typeof event.confidence !== 'number' || !Number.isFinite(event.confidence) || event.confidence < 0 || event.confidence > 1
      || event.reviewRequired !== true || event.verified !== false) {
      throw new Error(`Aksiyon tahmini ${index + 1} güvenli biçimde okunamadı.`);
    }
    return {
      id: `${event.action}-${Math.round(event.timeSeconds * 1000)}-${index}`,
      action: event.action as VideoAction,
      timeSeconds: event.timeSeconds,
      confidence: event.confidence,
      ...(result.simulation === true ? { simulated: true } : {}),
    };
  });
}
