import { useEffect, useRef, useState } from 'react';
import './video-analysis.css';
import {
  createReviewedActionAnnotationFile,
  createVideoActionAnnotationFile,
  createVideoAnalysisSetup,
  formatVideoDuration,
  parseActionCandidateFile,
  ANNOTATION_ACTIONS,
  isSupportedVideoFile,
  VIDEO_ACTIONS,
  type ActionAnnotation,
  type ActionCandidate,
  type AnnotationAction,
  type NormalizedPlayerBox,
  type VideoAction,
  type VideoInfo,
} from './video-analysis';

type Point = { x: number; y: number };

const rectFromPoints = (first: Point, second: Point): NormalizedPlayerBox => ({
  x: Math.min(first.x, second.x),
  y: Math.min(first.y, second.y),
  width: Math.abs(second.x - first.x),
  height: Math.abs(second.y - first.y),
});

const safeFileStem = (name: string) => name.replace(/\.[^.]+$/, '').replace(/[^a-z0-9_-]+/gi, '-').replace(/^-+|-+$/g, '').slice(0, 60) || 'mac-analiz';

export default function MatchVideoAnalysis() {
  const videoRef = useRef<HTMLVideoElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const candidateInputRef = useRef<HTMLInputElement>(null);
  const drawStart = useRef<Point | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [videoUrl, setVideoUrl] = useState('');
  const [videoInfo, setVideoInfo] = useState<VideoInfo | null>(null);
  const [currentTime, setCurrentTime] = useState(0);
  const [jerseyNumber, setJerseyNumber] = useState('');
  const [annotationAction, setAnnotationAction] = useState<AnnotationAction>('pass');
  const [annotations, setAnnotations] = useState<ActionAnnotation[]>([]);
  const [candidates, setCandidates] = useState<ActionCandidate[]>([]);
  const [candidateReviews, setCandidateReviews] = useState<Record<string, 'pending' | 'approved' | 'rejected'>>({});
  const [selectedActions, setSelectedActions] = useState<VideoAction[]>(['pass', 'shot', 'carry']);
  const [selection, setSelection] = useState<{ timeSeconds: number; box: NormalizedPlayerBox } | null>(null);
  const [drawing, setDrawing] = useState(false);
  const [draftBox, setDraftBox] = useState<NormalizedPlayerBox | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  useEffect(() => {
    if (!file) { setVideoUrl(''); return; }
    const url = URL.createObjectURL(file);
    setVideoUrl(url);
    return () => URL.revokeObjectURL(url);
  }, [file]);

  const loadFile = (candidate?: File) => {
    setError('');
    setNotice('');
    setVideoInfo(null);
    setCurrentTime(0);
    setSelection(null);
    setAnnotations([]);
    setCandidates([]);
    setCandidateReviews({});
    setDraftBox(null);
    setDrawing(false);
    setJerseyNumber('');
    if (!candidate) return;
    if (!isSupportedVideoFile(candidate)) {
      setFile(null);
      setError('MP4, WebM, MOV, M4V veya OGV biçiminde bir video seç. Dosya bu tarayıcıda açılabilmelidir.');
      if (inputRef.current) inputRef.current.value = '';
      return;
    }
    setFile(candidate);
  };

  const readMetadata = () => {
    const element = videoRef.current;
    if (!element || !file || !Number.isFinite(element.duration) || element.duration <= 0 || !element.videoWidth || !element.videoHeight) {
      setError('Video bilgileri okunamadı. Bilgisayarda desteklenen MP4 veya WebM dosyasıyla tekrar dene.');
      return;
    }
    setVideoInfo({
      fileName: file.name,
      fileSizeBytes: file.size,
      durationSeconds: element.duration,
      width: element.videoWidth,
      height: element.videoHeight,
    });
    setError('');
  };

  const pointFromEvent = (event: React.PointerEvent<SVGSVGElement>): Point => {
    const bounds = event.currentTarget.getBoundingClientRect();
    return {
      x: Math.max(0, Math.min(1, (event.clientX - bounds.left) / bounds.width)),
      y: Math.max(0, Math.min(1, (event.clientY - bounds.top) / bounds.height)),
    };
  };

  const startDrawing = (event: React.PointerEvent<SVGSVGElement>) => {
    if (!drawing || !videoRef.current || !videoInfo) return;
    if (!videoRef.current.paused) {
      setError('Önce videoyu duraklat, ardından oyuncu alanını çiz.');
      return;
    }
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    const point = pointFromEvent(event);
    drawStart.current = point;
    setDraftBox({ x: point.x, y: point.y, width: 0, height: 0 });
    setError('');
  };

  const moveDrawing = (event: React.PointerEvent<SVGSVGElement>) => {
    if (!drawing || !drawStart.current) return;
    setDraftBox(rectFromPoints(drawStart.current, pointFromEvent(event)));
  };

  const finishDrawing = (event: React.PointerEvent<SVGSVGElement>) => {
    if (!drawing || !drawStart.current || !videoRef.current) return;
    const box = rectFromPoints(drawStart.current, pointFromEvent(event));
    drawStart.current = null;
    setDraftBox(null);
    setDrawing(false);
    if (box.width < 0.012 || box.height < 0.012) {
      setError('Seçim çok küçük kaldı. Oyuncunun tamamına yakınını dikdörtgen içine al.');
      return;
    }
    if (selection) {
      setAnnotations([]);
      setCandidates([]);
      setCandidateReviews({});
    }
    setSelection({ timeSeconds: videoRef.current.currentTime, box });
    setError('');
    setNotice(selection
      ? 'Hedef oyuncu yeniden işaretlendi; önceki aksiyon etiketleri karışıklığı önlemek için temizlendi.'
      : 'Oyuncu referansı bu cihazda hazırlandı. Henüz otomatik analiz yapılmadı.');
  };

  const saveSetup = () => {
    if (!file || !videoInfo || !selection) return;
    try {
      const setup = createVideoAnalysisSetup(videoInfo, {
        ...selection,
        ...(jerseyNumber.trim() ? { jerseyNumber: jerseyNumber.trim() } : {}),
      }, selectedActions);
      const blob = new Blob([JSON.stringify(setup, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = `${safeFileStem(file.name)}-analiz-hazirligi.json`;
      anchor.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      setNotice('Analiz hazırlık dosyası indirildi. Video dosyasını da aynı klasörde tut; bu ilk sürüm henüz aksiyon tanıma çalıştırmıyor.');
      setError('');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Analiz hazırlık dosyası oluşturulamadı.');
    }
  };

  const addActionAnnotation = () => {
    if (!videoRef.current || !selection) return;
    const timeSeconds = Number(videoRef.current.currentTime.toFixed(2));
    const duplicate = annotations.some((item) => item.action === annotationAction && Math.abs(item.timeSeconds - timeSeconds) < 0.75);
    if (duplicate) {
      setError('Bu aksiyon aynı ana çok yakın zaten işaretlenmiş. Önce videoyu kontrol et.');
      return;
    }
    setAnnotations((current) => [...current, { id: crypto.randomUUID(), action: annotationAction, timeSeconds }].sort((a, b) => a.timeSeconds - b.timeSeconds));
    setError('');
    setNotice(`${ANNOTATION_ACTIONS.find((action) => action.id === annotationAction)?.label ?? 'Aksiyon'} etiketi ${formatVideoDuration(timeSeconds)} anına eklendi.`);
  };

  const removeActionAnnotation = (id: string) => setAnnotations((current) => current.filter((item) => item.id !== id));

  const saveAnnotations = () => {
    if (!file || !videoInfo || !selection || !annotations.length) return;
    try {
      const setup = createVideoAnalysisSetup(videoInfo, {
        ...selection,
        ...(jerseyNumber.trim() ? { jerseyNumber: jerseyNumber.trim() } : {}),
      }, selectedActions);
      const labels = createVideoActionAnnotationFile(setup, annotations);
      const blob = new Blob([JSON.stringify(labels, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = `${safeFileStem(file.name)}-aksiyon-etiketleri.json`;
      anchor.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      setNotice(`${labels.events.length} elle doğrulanmış etiket yerel JSON olarak indirildi; video dosyası eklenmedi.`);
      setError('');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Aksiyon etiketleri dışa aktarılamadı.');
    }
  };

  const loadActionCandidates = async (candidateFile?: File) => {
    if (!candidateFile || !videoInfo || !selection) return;
    setCandidates([]);
    setCandidateReviews({});
    try {
      const parsed = parseActionCandidateFile(JSON.parse(await candidateFile.text()), videoInfo, {
        ...selection,
        ...(jerseyNumber.trim() ? { jerseyNumber: jerseyNumber.trim() } : {}),
      });
      setCandidates(parsed);
      setCandidateReviews(Object.fromEntries(parsed.map((candidate) => [candidate.id, 'pending'])));
      if (candidateInputRef.current) candidateInputRef.current.value = '';
      setNotice(parsed.some((candidate) => candidate.simulated)
        ? `${parsed.length} sentetik demo adayı yüklendi. Bunlar gerçek analiz değildir ve doğrulanmış etiket olarak dışa aktarılamaz.`
        : `${parsed.length} otomatik aksiyon adayı yüklendi. Hiçbiri doğrulanmış sayılmaz; dışa aktarmadan önce her adayı incele.`);
      setError('');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Aksiyon tahmin dosyası okunamadı.');
      if (candidateInputRef.current) candidateInputRef.current.value = '';
    }
  };

  const setCandidateReview = (id: string, decision: 'approved' | 'rejected') => {
    setCandidateReviews((current) => ({ ...current, [id]: decision }));
    setNotice(decision === 'approved' ? 'Aday kullanıcı tarafından onaylandı.' : 'Aday reddedildi; dışa aktarıma eklenmeyecek.');
    setError('');
  };

  const jumpToCandidate = (timeSeconds: number) => {
    if (!videoRef.current) return;
    videoRef.current.pause();
    videoRef.current.currentTime = timeSeconds;
    setCurrentTime(timeSeconds);
  };

  const saveApprovedCandidates = () => {
    if (!file || !videoInfo || !selection) return;
    try {
      const setup = createVideoAnalysisSetup(videoInfo, {
        ...selection,
        ...(jerseyNumber.trim() ? { jerseyNumber: jerseyNumber.trim() } : {}),
      }, selectedActions);
      const labels = createReviewedActionAnnotationFile(setup, candidates, candidateReviews);
      const blob = new Blob([JSON.stringify(labels, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = `${safeFileStem(file.name)}-onayli-aksiyonlar.json`;
      anchor.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      setNotice(`${labels.events.length} kullanıcı onaylı aksiyon yerel JSON olarak indirildi; reddedilen veya bekleyen adaylar dışarıda bırakıldı.`);
      setError('');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Onaylı aksiyonlar dışa aktarılamadı.');
    }
  };

  const toggleAction = (action: VideoAction) => {
    setSelectedActions((current) => current.includes(action)
      ? current.filter((value) => value !== action)
      : [...current, action]);
  };

  return (
    <div className="video-analysis-workspace">
      <section className="card video-analysis-intro">
        <p className="eyebrow">YEREL MAÇ ANALİZİ · İLK ADIM</p>
        <h2>Videoyu ve oyuncunu seç</h2>
        <p className="empty-copy">Maç videosunu bilgisayarda aç, durdurduğun bir karede izlenecek oyuncuyu işaretle. Dosya bu sayfada yerel olarak açılır; sunucuya veya D1’e yüklenmez.</p>
      </section>

      <section className="card video-analysis-file">
        <div className="section-head compact"><div><p className="eyebrow">1 · MAÇ VİDEOSU</p><h2>Bilgisayardan video seç</h2></div><span aria-hidden="true">🎬</span></div>
        <input
          ref={inputRef}
          className="video-analysis-file__input"
          type="file"
          accept="video/*,.mp4,.webm,.mov,.m4v,.ogv"
          aria-label="Maç videosu seç"
          onChange={(event) => loadFile(event.target.files?.[0])}
        />
        <p className="field-help">Büyük maç dosyaları için bilgisayar kullan. Video sadece bu tarayıcı oturumunda açılır; sayfayı kapatınca yeniden seçmen gerekir.</p>
        {file && <div className="video-analysis-file__meta"><b>{file.name}</b><span>{(file.size / (1024 * 1024)).toFixed(1)} MB</span></div>}
        {file && videoUrl && (
          <>
            <div className={`video-analysis-player ${drawing ? 'is-selecting' : ''}`}>
              <video ref={videoRef} src={videoUrl} controls playsInline preload="metadata" onLoadedMetadata={() => { readMetadata(); setCurrentTime(0); }} onTimeUpdate={(event) => setCurrentTime(event.currentTarget.currentTime)} onError={() => setError('Bu video biçimi tarayıcıda açılamadı. MP4 (H.264) veya WebM deneyebilirsin.')} />
              <svg
                className="video-analysis-overlay"
                viewBox="0 0 1000 1000"
                preserveAspectRatio="none"
                aria-label={drawing ? 'Duraklatılmış görüntüde oyuncunun etrafını dikdörtgenle çiz' : undefined}
                onPointerDown={startDrawing}
                onPointerMove={moveDrawing}
                onPointerUp={finishDrawing}
                onPointerCancel={() => { drawStart.current = null; setDraftBox(null); }}
                style={{ pointerEvents: drawing ? 'auto' : 'none' }}
              >
                {selection && <rect className="video-analysis-overlay__selected" x={selection.box.x * 1000} y={selection.box.y * 1000} width={selection.box.width * 1000} height={selection.box.height * 1000} />}
                {draftBox && <rect className="video-analysis-overlay__draft" x={draftBox.x * 1000} y={draftBox.y * 1000} width={draftBox.width * 1000} height={draftBox.height * 1000} />}
              </svg>
              {drawing && <span className="video-analysis-player__hint">Oyuncunun etrafına dikdörtgen çiz</span>}
            </div>
            {videoInfo && <p className="video-analysis-dimensions">{formatVideoDuration(videoInfo.durationSeconds)} · {videoInfo.width}×{videoInfo.height}</p>}
          </>
        )}
      </section>

      {file && videoInfo && (
        <>
          <section className="card video-analysis-target">
            <div className="section-head compact"><div><p className="eyebrow">2 · HEDEF OYUNCU</p><h2>Maç boyu izlenecek kişi</h2></div><span aria-hidden="true">🎯</span></div>
            <p className="empty-copy">Videoyu net görünen bir anda durdur. “Oyuncuyu işaretle”ye basıp oyuncunun bedenini dikdörtgen içine al. Bu, ilk karedeki referansı hazırlar; uzun süre kadraj dışına çıkınca yeniden tanıma motoru sonraki aşamada eklenecek.</p>
            <label className="field-label video-analysis-target__number" htmlFor="video-analysis-jersey">Forma numarası <span>(varsa)</span></label>
            <input id="video-analysis-jersey" className="text-input" inputMode="numeric" autoComplete="off" maxLength={3} placeholder="Örn. 10" value={jerseyNumber} onChange={(event) => {
              setJerseyNumber(event.target.value.replace(/\D/g, '').slice(0, 3));
              setCandidates([]);
              setCandidateReviews({});
            }} />
            <div className="video-analysis-target__actions">
              <button className={drawing ? 'primary-button' : 'secondary-button'} type="button" disabled={!videoInfo} onClick={() => {
                if (videoRef.current && !videoRef.current.paused) { setError('Oyuncuyu işaretlemeden önce videoyu duraklat.'); return; }
                setDrawing((value) => !value);
                setDraftBox(null);
                setError('');
              }}>{drawing ? 'Seçim modundan çık' : selection ? 'Oyuncuyu yeniden işaretle' : 'Oyuncuyu işaretle'}</button>
              {selection && <span className="video-analysis-target__selected">✓ {formatVideoDuration(selection.timeSeconds)} karesinde seçildi</span>}
            </div>
            <p className="field-help">Aynı formayı giyen oyuncular arasında karışma olursa forma numarası ve kullanıcı düzeltmesi gerekir. Sistem emin olmadığı eşleşmeyi otomatik doğru kabul etmemelidir.</p>
          </section>

          <section className="card video-analysis-actions">
            <div className="section-head compact"><div><p className="eyebrow">3 · ANALİZ HEDEFİ</p><h2>Hangi aksiyonları bulalım?</h2></div><span aria-hidden="true">⚽</span></div>
            {VIDEO_ACTIONS.map((action) => <label className="goal-row" key={action.id}><input type="checkbox" checked={selectedActions.includes(action.id)} onChange={() => toggleAction(action.id)} /><span><b>{action.label}</b><small>Otomatik tanıma modelinin sonraki aşama hedefi</small></span></label>)}
          </section>

          <section className="card video-action-labeler">
            <div className="section-head compact"><div><p className="eyebrow">4 · YEREL ETİKETLEME</p><h2>Aksiyon örneklerini işaretle</h2></div><span aria-hidden="true">✍️</span></div>
            <p className="empty-copy">Videoyu izlerken aksiyon anında bu düğmeye bas. Elle doğrulanmış zamanlar, sabit kamera görüntüsüne uygun modeli daha sonra eğitip sınamak için etiket dosyası oluşturur; otomatik tahmin değildir.</p>
            <label className="field-label" htmlFor="video-analysis-action-label">İşaretlenecek aksiyon
              <select id="video-analysis-action-label" value={annotationAction} onChange={(event) => setAnnotationAction(event.target.value as AnnotationAction)}>
                {ANNOTATION_ACTIONS.map((action) => <option key={action.id} value={action.id}>{action.label}</option>)}
              </select>
            </label>
            <div className="video-action-labeler__controls">
              <span className="video-action-labeler__time">{formatVideoDuration(currentTime)}</span>
              <button className="secondary-button" type="button" disabled={!selection || !videoInfo} onClick={addActionAnnotation}>Bu anı etiketle</button>
            </div>
            {annotations.length > 0 ? <>
              <ul className="video-action-label-list" aria-label="Elle eklenen aksiyon etiketleri">
                {annotations.map((item) => <li key={item.id}>
                  <time>{formatVideoDuration(item.timeSeconds)}</time>
                  <b>{ANNOTATION_ACTIONS.find((action) => action.id === item.action)?.label ?? item.action}</b>
                  <button className="video-action-label-list__remove" type="button" aria-label={`${formatVideoDuration(item.timeSeconds)} etiketini sil`} onClick={() => removeActionAnnotation(item.id)}>×</button>
                </li>)}
              </ul>
              <button className="secondary-button full-button" type="button" onClick={saveAnnotations}>Etiketleri yerel JSON indir · {annotations.length}</button>
            </> : <p className="field-help">Henüz etiket yok. Etiketler sayfa açıkken bu oturumda tutulur; kalıcı yerel dosya için JSON olarak indir.</p>}
          </section>

          <section className="card video-action-review">
            <div className="section-head compact"><div><p className="eyebrow">5 · OTOMATİK ADAY İNCELEMESİ</p><h2>Aksiyon tahminlerini doğrula</h2></div><span aria-hidden="true">🔎</span></div>
            <p className="empty-copy">Yerel çıkarım aracı tarafından oluşturulan JSON’u buraya yükle. Her adayı videoda kontrol edip onayla veya reddet. Yüzde modelin ham skorudur, doğruluk oranı değildir. Bekleyen ve reddedilen adaylar dışa aktarılmaz; onaylananlar kullanıcı doğrulamasıyla işaretlenir.</p>
            <input ref={candidateInputRef} className="video-analysis-file__input" type="file" accept="application/json,.json" aria-label="Otomatik aksiyon tahmin JSON dosyası seç" onChange={(event) => loadActionCandidates(event.target.files?.[0])} />
            <button className="secondary-button" type="button" disabled={!selection || !videoInfo} onClick={() => candidateInputRef.current?.click()}>Aksiyon tahmin JSON’u yükle</button>
            {candidates.length > 0 ? <>
              <ul className="video-action-review__list" aria-label="İncelenecek otomatik aksiyonlar">
                {candidates.map((candidate) => {
                  const status = candidateReviews[candidate.id] ?? 'pending';
                  const simulated = candidate.simulated === true;
                  const actionLabel = VIDEO_ACTIONS.find((action) => action.id === candidate.action)?.label ?? candidate.action;
                  return <li className={`video-action-review__item is-${simulated ? 'simulated' : status}`} key={candidate.id}>
                    <div className="video-action-review__summary">
                      <time>{formatVideoDuration(candidate.timeSeconds)}</time>
                      <b>{actionLabel}</b>
                      <span>Model skoru {Math.round(candidate.confidence * 100)}%</span>
                      <strong>{simulated ? 'SENTETİK DEMO · GERÇEK DEĞİL' : status === 'approved' ? 'Onaylandı' : status === 'rejected' ? 'Reddedildi' : 'Bekliyor'}</strong>
                    </div>
                    <div className="video-action-review__controls">
                      <button className="secondary-button" type="button" onClick={() => jumpToCandidate(candidate.timeSeconds)}>Videoda aç</button>
                      {!simulated && <>
                        <button className="secondary-button" type="button" aria-pressed={status === 'approved'} onClick={() => setCandidateReview(candidate.id, 'approved')}>Doğru</button>
                        <button className="secondary-button" type="button" aria-pressed={status === 'rejected'} onClick={() => setCandidateReview(candidate.id, 'rejected')}>Yanlış</button>
                      </>}
                    </div>
                  </li>;
                })}
              </ul>
              <button className="primary-button full-button" type="button" disabled={!candidates.some((candidate) => candidate.simulated !== true && candidateReviews[candidate.id] === 'approved')} onClick={saveApprovedCandidates}>Yalnızca onaylananları indir · {candidates.filter((candidate) => candidate.simulated !== true && candidateReviews[candidate.id] === 'approved').length}</button>
            </> : <p className="field-help">Henüz tahmin dosyası yüklenmedi. Bu arayüz otomatik analiz çalıştırmaz.</p>}
          </section>

          <button className="primary-button full-button video-analysis-export" type="button" disabled={!selection || selectedActions.length === 0} onClick={saveSetup}>Analiz hazırlık dosyasını indir</button>
          <p className="video-analysis-note">Yerel analiz aracı oyuncu izini oluşturmaya çalışır; uzun kadraj dışı aralıklar ve kimlik belirsizlikleri raporlanır. Aksiyon tahmini ve D1’e kayıt henüz bağlı değildir. Bu sayfa videoyu veya etiketleri sunucuya yüklemez.</p>
        </>
      )}

      {error && <p className="video-analysis-message is-error" role="alert">{error}</p>}
      {notice && <p className="video-analysis-message" role="status">{notice}</p>}
      {!file && <section className="card video-analysis-next"><p className="eyebrow">BİLGİ</p><h2>Önce videoyu seç</h2><p className="empty-copy">İlk denemede kısa bir maç kesiti kullan. Hedef oyuncu net görünen, mümkünse daha sonra kadrajdan çıkıp tekrar girdiği bir bölüm içersin.</p></section>}
    </div>
  );
}
