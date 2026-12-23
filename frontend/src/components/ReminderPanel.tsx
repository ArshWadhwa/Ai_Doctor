import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { BellRing, RefreshCw, Send } from 'lucide-react';
import { getTelegramLink, reminders, type ReminderSummary } from '../services/api';

const display = (when: string) => new Date(when).toLocaleString(undefined, {
  day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit',
});

function tomorrow() {
  const date = new Date();
  date.setDate(date.getDate() + 1);
  date.setHours(9, 0, 0, 0);
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

const outcomes: Record<string, string> = {
  better: 'Feeling better', same: 'About the same', worse: 'Feeling worse',
  done: 'Done', skip: 'Skipped', snooze: 'Snoozed',
};

export default function ReminderPanel({ visit }: { visit?: string }) {
  const [data, setData] = useState<ReminderSummary>();
  const [version, refresh] = useState(0);
  const [purpose, choose] = useState('recovery');
  const [time, setTime] = useState(tomorrow);
  const [days, setDays] = useState('1');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [history, showHistory] = useState(false);
  const [cancel, setCancel] = useState('');
  useEffect(() => {
    let active = true;
    let loading = false;
    async function load() {
      if (loading || document.hidden) return;
      loading = true;
      try {
        const result = await reminders.list(visit);
        if (active) { setData(result); setError(''); }
      } catch {
        if (active) setError('Couldn’t refresh reminders.');
      } finally { loading = false; }
    }
    load();
    const timer = window.setInterval(load, 60000);
    window.addEventListener('focus', load);
    return () => { active = false; clearInterval(timer); window.removeEventListener('focus', load); };
  }, [version, visit]);

  async function change(id?: string) {
    setBusy(true); setError(''); setNotice('');
    try {
      if (id) {
        await reminders.cancel(id);
        setCancel('');
        setNotice('Reminder cancelled.');
      } else if (visit) {
        const date = new Date(time);
        if (!(date.getTime() > Date.now())) { setError('Choose a future time.'); return; }
        await reminders.add(visit, purpose, date.toISOString(), purpose === 'medicine' ? Number(days) : 1);
        setNotice('Scheduled for ' + display(time) + '.');
        showHistory(false);
      }
      refresh(v => v + 1);
    } catch (e: any) {
      setError(e.response?.data?.detail || 'Couldn’t confirm the change. Refresh before retrying.');
    } finally { setBusy(false); }
  }

  const upcoming = data?.upcoming.filter(row => !visit || row.consultation_id === visit);
  const recent = data?.recent.filter(row => !visit || row.reminders.consultation_id === visit);
  return <section className="panel follow-ups">
    <div className="panel-title">
      <h2><BellRing size={19} /> {visit ? 'Plan a reminder' : 'Telegram reminders'}</h2>
      <button type="button" className="icon-btn" aria-label="Refresh reminders" onClick={() => refresh(v => v + 1)}><RefreshCw size={15}/></button>
    </div>
    {data?.connected === false && <>
      <p>Connect your private Telegram chat for follow-ups and check-ins. Tap Start in Telegram, then return here.</p>
      <button type="button" className="primary-btn" disabled={busy} onClick={async () => {
        setBusy(true);
        const tab = window.open('about:blank', '_blank');
        try {
          const url = await getTelegramLink();
          if (tab) { tab.opener = null; tab.location.href = url; }
          else window.location.assign(url);
        } catch { tab?.close(); setError('Unable to connect. Please retry.'); }
        finally { setBusy(false); }
      }}><Send size={15}/> Connect Telegram</button>
    </>}
    {data?.connected && <>
      {!visit && <label className="checkin-toggle">
        <input type="checkbox" checked={!!data.automatic} disabled={busy} onChange={async e => {
          const enabled = e.target.checked;
          setBusy(true); setNotice('');
          try {
            await reminders.checkins(enabled);
            setData({ ...data, automatic: enabled });
            setNotice(enabled ? 'Check-ins enabled for future visits.' : 'Off for future visits. Existing reminders are unchanged.');
            refresh(v => v + 1);
          } catch { setError('Couldn’t change check-ins.'); }
          finally { setBusy(false); }
        }}/>
        Ask how I’m feeling on Telegram 24 hours after each new consultation
      </label>}
      {visit && <form onSubmit={e => { e.preventDefault(); change(); }}>
        <label>Reminder
          <select value={purpose} onChange={e => { choose(e.target.value); setNotice(''); }}>
            <option value="recovery">Recovery check-in</option>
            <option value="followup">Doctor follow-up</option>
            <option value="medicine">Medicine reminder</option>
          </select>
        </label>
        <label>First alert · {Intl.DateTimeFormat().resolvedOptions().timeZone}
          <input type="datetime-local" required value={time} onChange={e => setTime(e.target.value)}/>
        </label>
        {purpose === 'medicine' && <>
          <label>Number of days · one alert per day
            <input type="number" required min="1" max="365" value={days} onChange={e => setDays(e.target.value)}/>
          </label>
          <p>Check the time and duration against your prescription. Telegram delivery can be delayed.</p>
        </>}
        <button className="primary-btn" disabled={busy}><Send size={15}/> Confirm Telegram reminder</button>
      </form>}
      <div className="reminder-tabs">
        <button type="button" aria-pressed={!history} onClick={() => showHistory(false)}>Upcoming</button>
        <button type="button" aria-pressed={history} onClick={() => showHistory(true)}>Recent activity</button>
      </div>
      {history ? recent?.length ? recent.map((item,i) => <div className="reminder-row" key={i}>
        <div><b>{item.reminders.title}</b><small>{display(item.due_at)}</small></div>
        <span>{outcomes[item.response || ''] || 'Sent'}</span>
      </div>) : <p>No recent activity.</p> :
        upcoming?.length ? upcoming.map(row => <div className="reminder-row" key={row.id}>
          <div><b>{!visit && row.consultation_id ? <Link to="/consultation-history" state={{ reportId: row.consultation_id }}>{row.title}</Link> : row.title}</b>
            <small>{display(row.when)}{row.rrule && ' · Daily'}</small></div>
          {cancel === row.id ? <><button type="button" disabled={busy} onClick={() => change(row.id)}>Confirm cancel</button>
            <button type="button" onClick={() => setCancel('')}>Keep</button></> :
            <button type="button" onClick={() => setCancel(row.id)}>Cancel</button>}
        </div>) : <p>No upcoming reminders. {!visit && <Link to="/consultation-history">Open a visit to add one.</Link>}</p>}
    </>}
    {notice && <p role="status">{notice}</p>}
    {error && <p role="alert">{error}</p>}
  </section>;
}
