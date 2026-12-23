import ReminderPanel from './ReminderPanel';
import React, { useEffect, useState } from 'react';
import { useAuth } from '../contexts/AuthContext';
import { Link, useOutletContext } from 'react-router-dom';
import {
  Activity, ArrowRight, ArrowUpRight, CalendarDays, ChevronLeft, ChevronRight,
  CircleCheck, FileHeart, Files, Image, Mic, Plus, Stethoscope, X
} from 'lucide-react';
import { consultationService, healthMetricsService, supabase, type Consultation } from '../services/database';
import type { WorkspaceContext } from './Workspace';

const actions = [
  { title: 'Record voice', art: 'voice', to: '/consultation?mode=voice' },
  { title: 'Upload image', art: 'photo', to: '/consultation?mode=image' },
  { title: 'Scan a bill', art: 'bill', to: '/bills' },
];

const types = {
  voice: { title: 'Symptom consultation', icon: Mic },
  image: { title: 'Image consultation', icon: Image },
  combined: { title: 'Combined consultation', icon: Files },
};
const shortDate: Intl.DateTimeFormatOptions = { month: 'short', day: 'numeric', year: 'numeric' };

type Summary = Pick<Consultation, 'id' | 'created_at' | 'consultation_type' | 'status'>;
function ConsultationList({ records }: { records: Summary[] }) {
  return <div className="record-list">
    {records.map(record => {
      const { title, icon: Icon } = types[record.consultation_type] || types.voice;
      const date = new Date(record.created_at);
      return <Link key={record.id} to="/consultation-history" state={{ reportId: record.id }}>
        <span className={`record-icon ${record.consultation_type}`}><Icon size={19} /></span>
        <div>
          <b>{title}</b>
          <time dateTime={record.created_at}>{date.toLocaleDateString('en-US', shortDate)} · {date.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' })}</time>
        </div>
        <span className={`status ${record.status}`}>{record.status}</span>
        <ChevronRight size={17} />
      </Link>;
    })}
  </div>;
}

function Calendar({ userId }: { userId: string }) {
  const now = new Date();
  const [month, setMonth] = useState(() => new Date(now.getFullYear(), now.getMonth(), 1));
  const [day, setDay] = useState<number>();
  const [records, setRecords] = useState<Summary[]>([]);
  const [status, setStatus] = useState<'loading' | 'error' | 'ready'>('loading');
  const year = month.getFullYear();
  const index = month.getMonth();
  const thisMonth = year === now.getFullYear() && index === now.getMonth();
  const count = new Date(year, index + 1, 0).getDate();
  const offset = (month.getDay() + 6) % 7;
  const monthLabel = month.toLocaleDateString('en-US', { month: 'long', year: 'numeric' });

  useEffect(() => {
    let current = true;
    async function loadMonth() {
      const { data, error } = await supabase.from('consultations')
        .select('id,created_at,consultation_type,status')
        .eq('user_id', userId)
        .gte('created_at', new Date(year, index, 1).toISOString())
        .lt('created_at', new Date(year, index + 1, 1).toISOString())
        .order('created_at', { ascending: false });
      if (!current) return;
      if (error) { setStatus('error'); return; }
      setRecords(data || []);
      setStatus('ready');
    }
    loadMonth().catch(() => { if (current) setStatus('error'); });
    return () => { current = false; };
  }, [userId, year, index]);

  const move = (step: number) => {
    setDay(undefined);
    setRecords([]);
    setStatus('loading');
    setMonth(new Date(year, index + step, 1));
  };
  const days = new Set(records.map(record => new Date(record.created_at).getDate()));
  const selected = records.filter(record => new Date(record.created_at).getDate() === day);

  return <section className="panel calendar" aria-label="Consultation calendar">
    <div className="panel-title">
      <h2 aria-live="polite">{monthLabel}</h2>
      <div>
        <button className="icon-btn" onClick={() => move(-1)} aria-label="Previous month"><ChevronLeft size={17} /></button>
        <button className="icon-btn" onClick={() => move(1)} aria-label="Next month"><ChevronRight size={17} /></button>
      </div>
    </div>
    <div className="dates">
      {['Mo','Tu','We','Th','Fr','Sa','Su'].map(label => <small key={label}>{label}</small>)}
      {Array.from({length: Math.ceil((offset + count) / 7) * 7}, (_, i) => {
        const n = i - offset + 1;
        const date = new Date(year, index, n);
        if (n < 1 || n > count) return <span key={i} aria-hidden="true">{date.getDate()}</span>;
        return <button key={i} onClick={() => setDay(day === n ? undefined : n)}
          className={days.has(n) ? 'has-record' : ''}
          aria-pressed={day === n} aria-current={thisMonth && n === now.getDate() ? 'date' : undefined}
          aria-label={date.toLocaleDateString('en-US', shortDate) + (days.has(n) ? ', consultation' : '')}>{n}</button>;
      })}
    </div>
    <div className="calendar-key">
      {status === 'ready' ? <><i />Consultation</> : status === 'loading' ? 'Loading calendar…' : 'Calendar unavailable'}
      {!thisMonth && <button onClick={() => move((now.getFullYear() - year) * 12 + now.getMonth() - index)}>Today</button>}
    </div>
    {day && status === 'ready' && <div className="day-detail" aria-live="polite">
      <div className="panel-title">
        <b>{new Date(year, index, day).toLocaleDateString('en-US', shortDate)}</b>
        <button onClick={() => setDay(undefined)} aria-label="Clear selected date"><X size={16} /></button>
      </div>
      {selected.length ? <ConsultationList records={selected} /> : <p>No consultations on this date.</p>}
    </div>}
  </section>;
}

type Stats = { total: number; completed: number; thisMonth: number };
export default function Dashboard() {
  const { name } = useOutletContext<WorkspaceContext>();
  const { user } = useAuth();
  const id = user!.id;
  const [stats, setStats] = useState<Stats>();
  const [symptoms, setSymptoms] = useState<number>();
  const [recent, setRecent] = useState<Consultation[] | null>();
  const [refresh, setRefresh] = useState(0);
  const hour = new Date().getHours();

  useEffect(() => {
    let current = true;
    consultationService.getConsultations(id, 5).then(({ data, error }) => {
      if (current) setRecent(error ? null : data || []);
    }).catch(() => { if (current) setRecent(null); });
    consultationService.getConsultationStats(id).then(result => {
      if (current && !result.error) setStats(result);
    }).catch(() => { if (current) setStats(undefined); });
    healthMetricsService.getHealthInsights(id).then(({ commonSymptoms, error }) => {
      if (current && !error) setSymptoms(commonSymptoms.length);
    }).catch(() => { if (current) setSymptoms(undefined); });
    return () => { current = false; };
  }, [id, refresh]);

  return <main className="dashboard-grid">
    <div className="dashboard-primary">
      <section className="welcome">
        <div className="theme-art" />
        <div className="welcome-copy">
          <h2>Good {hour < 12 ? 'morning' : hour < 18 ? 'afternoon' : 'evening'}, {name.trim().split(/\s+/)[0]}!</h2>
          <p>How are you feeling today?</p>
          <Link className="primary-btn" to="/consultation"><Plus size={18} />New consultation</Link>
        </div>
      </section>
      <section className="quick-actions">
        <h2>Quick actions</h2>
        <div className="action-grid">
          {actions.map(action => <Link key={action.art} to={action.to} className={action.art}>
            <span className={`action-art ${action.art}`} aria-hidden="true" />
            <span className="action-arrow"><ArrowUpRight size={17} /></span>
            <b>{action.title}</b>
          </Link>)}
        </div>
      </section>
      <ReminderPanel key={id} />
      <section className="panel recent">
        <div className="panel-title">
          <h2>Recent consultations</h2>
          <Link to="/consultation-history">View all <ArrowRight size={15} /></Link>
        </div>
        {recent === undefined ? <p role="status">Loading consultations…</p> :
          recent === null ? <p role="alert">Couldn’t load consultations. <button onClick={() => { setRecent(undefined); setRefresh(refresh + 1); }}>Try again</button></p> :
          recent.length ? <ConsultationList records={recent} /> :
          <div className="empty-records">
            <FileHeart size={30} /><b>No consultations yet</b>
            <p>Your first consultation will appear here.</p>
            <Link to="/consultation">Start a consultation <ArrowRight size={15} /></Link>
          </div>}
      </section>
    </div>
    <div className="dashboard-secondary">
      <Calendar userId={id} />
      <section className="panel overview">
        <div className="panel-title">
          <h2>Health overview</h2>
          <Link className="icon-btn" to="/health-insights" aria-label="View health insights"><ArrowUpRight size={18} /></Link>
        </div>
        {[
          { label: 'Total consultations', value: stats?.total, icon: Stethoscope, color: 'blue' },
          { label: 'This month', value: stats?.thisMonth, icon: CalendarDays, color: 'voice' },
          { label: 'Completed', value: stats?.completed, icon: CircleCheck, color: 'photo' },
          { label: 'Common symptoms', value: symptoms, icon: Activity, color: 'bill' },
        ].map(({ label, icon: Icon, value, color }) => <div className="metric" key={label}>
          <span className={`record-icon ${color}`}><Icon size={19} /></span>{label}<b>{value ?? '—'}</b>
        </div>)}
      </section>
    </div>
  </main>;
}
