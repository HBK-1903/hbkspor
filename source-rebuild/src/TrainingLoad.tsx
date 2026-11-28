import { useMemo } from 'react';
import type { TrainingSession } from './types';
import { formatLoadWeekLabel, getLocalWeekdayLabel, getTrainingLoadSummary, isCurrentLocalDate } from './training-load';
import './training-load.css';

const fmt = (value: number) => new Intl.NumberFormat('tr-TR', { maximumFractionDigits: 0 }).format(value);

export default function TrainingLoad({ sessions, demoMode = false }: { sessions: TrainingSession[]; demoMode?: boolean }) {
  const summary = useMemo(() => getTrainingLoadSummary(demoMode ? [] : sessions), [demoMode, sessions]);
  const current = summary.weeks[summary.weeks.length - 1];
  const maxWeekLoad = Math.max(1, ...summary.weeks.map((week) => week.load));
  const maxDayLoad = Math.max(1, ...summary.currentWeekDays.map((day) => day.load));

  return <div className="training-load-workspace">
    <section className="card training-load-intro">
      <div className="section-head compact"><div><p className="eyebrow">ÖZ BİLDİRİMLİ ANTRENMAN YÜKÜ</p><h2>Seans eforu ve süre</h2></div><span aria-hidden="true">📊</span></div>
      <p className="empty-copy">Her seans sonrası zorluk puanını (RPE 0–10) ve süreyi kullanarak basit bir iç yük özeti oluştur. Hesap: RPE × dakika = keyfi birim (AU). Eski ve RPE girilmemiş kayıtlar tahmin edilmez.</p>
      <p className="training-load-disclaimer">Bu yalnızca girdiğin değerlerin özetidir; sakatlık riski, hazır oluş veya sağlık durumu tahmini değildir. Tek başına antrenman kararına dayanak yapma.</p>
    </section>
    {demoMode ? <section className="card training-load-empty"><h3>Demo verisi hariç tutuldu</h3><p className="empty-copy">Kişisel seanslarını kaydettiğinde yük özeti burada görünür.</p></section> : <>
      <section className="card training-load-current">
        <div><p className="eyebrow">BU HAFTA · {formatLoadWeekLabel(current.startDate, current.endDate)}</p><strong>{fmt(current.load)}</strong><span> AU</span></div>
        <p>{current.ratedSessions}/{current.eligibleSessions} çalışmaya RPE girilmiş</p>
      </section>
      <section className="card training-load-chart">
        <div className="section-head compact"><div><p className="eyebrow">SON 4 HAFTA</p><h2>Kaydedilen haftalık yük</h2></div><span>↗</span></div>
        {summary.weeks.map((week, index) => <div className="training-load-week" key={week.startDate}>
          <span className="training-load-week__label">{formatLoadWeekLabel(week.startDate, week.endDate)}{index === 3 ? ' · şimdi' : ''}</span>
          <div className="training-load-week__track" role="meter" aria-label={`${formatLoadWeekLabel(week.startDate, week.endDate)} seans yükü`} aria-valuemin={0} aria-valuemax={maxWeekLoad} aria-valuenow={week.load}><i style={{ width: `${week.load ? Math.max(3, (week.load / maxWeekLoad) * 100) : 0}%` }} /></div>
          <b>{fmt(week.load)}</b><small>{week.ratedSessions}/{week.eligibleSessions} RPE</small>
        </div>)}
      </section>
      <section className="card training-load-chart">
        <div className="section-head compact"><div><p className="eyebrow">BU HAFTA · GÜNLÜK</p><h2>Günlük dağılım</h2></div><span>▦</span></div>
        <div className="training-load-days">{summary.currentWeekDays.map((day) => <div className="training-load-day" key={day.date} aria-label={`${day.date}: ${fmt(day.load)} AU`}>
          <span>{getLocalWeekdayLabel(day.date)}</span>
          <div className="training-load-day__area"><i className={isCurrentLocalDate(day.date) ? 'is-today' : ''} style={{ height: `${day.load ? Math.max(5, (day.load / maxDayLoad) * 100) : 0}%` }} /></div>
          <b>{day.load ? fmt(day.load) : '·'}</b>
        </div>)}</div>
      </section>
      <p className="training-load-footnote">Yalnızca süre ve RPE birlikte bulunan, dinlenme olmayan seanslar sayılır. Boş kayıtlar sıfır yük olarak yorumlanmaz; karşılaştırma için düzenli kayıt gir.</p>
    </>}
  </div>;
}
