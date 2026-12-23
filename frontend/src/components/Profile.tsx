import React, { useState, useEffect, useMemo } from 'react';
import type { WorkspaceContext } from './Workspace';
import { useOutletContext, useNavigate, Link } from 'react-router-dom';
import { useAuth } from '../contexts/AuthContext';
import { supabase } from '../services/database';
import { pharmacyService, profileApi, getTelegramLink, reminders } from '../services/api';
import {
  User,
  ShieldCheck,
  Save,
  Loader,
  CheckCircle2,
  AlertCircle,
  Trash2,
  Globe,
  Send,
  BellRing,
} from 'lucide-react';

const COMMON_TIMEZONES = [
  'Asia/Kolkata',
  'Asia/Dubai',
  'Asia/Singapore',
  'Europe/London',
  'Europe/Berlin',
  'America/New_York',
  'America/Chicago',
  'America/Denver',
  'America/Los_Angeles',
  'Australia/Sydney',
  'UTC',
];

const Profile: React.FC = () => {
  const { user, signOut } = useAuth();
  const navigate = useNavigate();
  const { setName } = useOutletContext<WorkspaceContext>();

  const detectedTz = useMemo(() => {
    try {
      return Intl.DateTimeFormat().resolvedOptions().timeZone || 'Asia/Kolkata';
    } catch {
      return 'Asia/Kolkata';
    }
  }, []);

  const timezoneOptions = useMemo(() => {
    const set = new Set([detectedTz, ...COMMON_TIMEZONES]);
    return Array.from(set);
  }, [detectedTz]);

  const [initializing, setInitializing] = useState(true);
  const [loading, setLoading] = useState(false);
  const [connectingTg, setConnectingTg] = useState(false);
  const [togglingCheckin, setTogglingCheckin] = useState(false);
  const [deletingAll, setDeletingAll] = useState(false);
  const [confirmDeleteOpen, setConfirmDeleteOpen] = useState(false);
  const [message, setMessage] = useState<{ type: 'success' | 'error'; text: string } | null>(null);

  const [firstName, setFirstName] = useState('');
  const [lastName, setLastName] = useState('');
  const [email, setEmail] = useState('');
  const [timezone, setTimezone] = useState(detectedTz);
  const [telegramConnected, setTelegramConnected] = useState(false);
  const [autoCheckin, setAutoCheckin] = useState(false);

  const loadUserProfile = React.useCallback(async (): Promise<void> => {
    if (!user?.id) return;
    setInitializing(true);
    try {
      const data = await profileApi.get();
      setFirstName(data.first_name || '');
      setLastName(data.last_name || '');
      setEmail(data.email || user.email || '');
      setTimezone(data.timezone || detectedTz);
      setTelegramConnected(Boolean(data.telegram_connected));
      setAutoCheckin(Boolean(data.auto_checkin));
    } catch {
      // Fallback to read-only Supabase select + auth metadata if backend is unreachable
      try {
        const { data } = await supabase
          .from('users')
          .select('first_name,last_name,email,timezone,telegram_chat_id,auto_checkin')
          .eq('id', user.id)
          .maybeSingle();
        if (data) {
          setFirstName(data.first_name || '');
          setLastName(data.last_name || '');
          setEmail(data.email || user.email || '');
          setTimezone(data.timezone || detectedTz);
          setTelegramConnected(Boolean(data.telegram_chat_id));
          setAutoCheckin(Boolean(data.auto_checkin));
        } else {
          const full = String(user.user_metadata?.full_name || '').trim();
          const parts = full ? full.split(/\s+/) : [];
          setFirstName(parts[0] || '');
          setLastName(parts.slice(1).join(' '));
          setEmail(user.email || '');
        }
      } catch (err) {
        console.error('Error loading profile:', err);
        setMessage({ type: 'error', text: 'Failed to load profile. Please refresh the page.' });
      }
    } finally {
      setInitializing(false);
    }
  }, [user, detectedTz]);

  useEffect(() => {
    loadUserProfile();
  }, [loadUserProfile]);

  const handleSaveProfile = async (e?: React.FormEvent): Promise<void> => {
    if (e) e.preventDefault();
    if (!user?.id) return;

    setLoading(true);
    setMessage(null);

    try {
      const updated = await profileApi.update({
        first_name: firstName.trim(),
        last_name: lastName.trim(),
        email: (email || user.email || '').trim(),
        timezone,
      });

      setFirstName(updated.first_name);
      setLastName(updated.last_name);
      setEmail(updated.email || user.email || '');
      setTimezone(updated.timezone);
      setName([updated.first_name, updated.last_name].filter(Boolean).join(' ').trim());
      setMessage({ type: 'success', text: 'Profile and timezone preferences saved.' });
    } catch (err: any) {
      const detail = err?.response?.data?.detail;
      setMessage({
        type: 'error',
        text: typeof detail === 'string' ? detail : 'Failed to save profile changes. Please try again.',
      });
    } finally {
      setLoading(false);
    }
  };

  const handleConnectTelegram = async (): Promise<void> => {
    setConnectingTg(true);
    setMessage(null);
    const tab = window.open('about:blank', '_blank');
    try {
      const url = await getTelegramLink();
      if (tab) {
        tab.opener = null;
        tab.location.href = url;
      } else {
        window.location.assign(url);
      }
    } catch {
      tab?.close();
      setMessage({ type: 'error', text: 'Unable to generate Telegram link. Please retry.' });
    } finally {
      setConnectingTg(false);
    }
  };

  const handleToggleAutoCheckin = async (enabled: boolean): Promise<void> => {
    setTogglingCheckin(true);
    setMessage(null);
    try {
      await reminders.checkins(enabled);
      setAutoCheckin(enabled);
      setMessage({
        type: 'success',
        text: enabled
          ? '24-hour post-consultation check-ins enabled.'
          : 'Automatic post-consultation check-ins turned off.',
      });
    } catch (err: any) {
      const detail = err?.response?.data?.detail;
      setMessage({
        type: 'error',
        text: typeof detail === 'string' ? detail : 'Could not update check-in preference.',
      });
    } finally {
      setTogglingCheckin(false);
    }
  };

  return (
    <div className="subpage profile">
      <div className="page-intro">
        <div>
          <h2 className="section-heading">Profile &amp; preferences</h2>
          <p>Manage your personal details, timezone, Telegram reminders, and account data.</p>
        </div>
      </div>

      {message && (
        <div
          role="status"
          className={`p-4 rounded-2xl flex items-center gap-3 text-xs sm:text-sm ${
            message.type === 'success'
              ? 'bg-emerald-50 text-emerald-800 border border-emerald-200'
              : 'bg-red-50 text-red-800 border border-red-200'
          }`}
        >
          {message.type === 'success' ? <CheckCircle2 size={16} /> : <AlertCircle size={16} />}
          <span>{message.text}</span>
        </div>
      )}

      <form onSubmit={handleSaveProfile} className="space-y-6">
        {/* Personal Details Card */}
        <div className="bg-white rounded-3xl border border-slate-200/80 shadow-md p-6 sm:p-8 space-y-6">
          <div className="flex items-center gap-2 pb-4 border-b border-slate-100">
            <User size={18} className="text-blue-600" />
            <h2 className="text-base font-bold text-slate-900">Personal Information</h2>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div>
              <label htmlFor="firstName" className="block text-xs font-semibold text-slate-700 mb-1.5">
                First Name
              </label>
              <input
                type="text"
                id="firstName"
                value={firstName}
                disabled={initializing}
                onChange={(e) => setFirstName(e.target.value)}
                placeholder="First name"
                className="w-full px-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl text-sm focus:outline-none focus:ring-2 focus:ring-blue-600 focus:bg-white transition-all disabled:opacity-60"
              />
            </div>
            <div>
              <label htmlFor="lastName" className="block text-xs font-semibold text-slate-700 mb-1.5">
                Last Name
              </label>
              <input
                type="text"
                id="lastName"
                value={lastName}
                disabled={initializing}
                onChange={(e) => setLastName(e.target.value)}
                placeholder="Last name"
                className="w-full px-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl text-sm focus:outline-none focus:ring-2 focus:ring-blue-600 focus:bg-white transition-all disabled:opacity-60"
              />
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div>
              <label htmlFor="email" className="block text-xs font-semibold text-slate-700 mb-1.5">
                Email Address
              </label>
              <input
                type="email"
                id="email"
                value={email}
                disabled={initializing}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="name@domain.com"
                className="w-full px-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl text-sm focus:outline-none focus:ring-2 focus:ring-blue-600 focus:bg-white transition-all disabled:opacity-60"
              />
            </div>
            <div>
              <label htmlFor="timezone" className="block text-xs font-semibold text-slate-700 mb-1.5">
                <span className="inline-flex items-center gap-1.5">
                  <Globe size={13} className="text-slate-500" />
                  Timezone
                </span>
              </label>
              <select
                id="timezone"
                value={timezone}
                disabled={initializing}
                onChange={(e) => setTimezone(e.target.value)}
                className="w-full px-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl text-sm focus:outline-none focus:ring-2 focus:ring-blue-600 focus:bg-white transition-all disabled:opacity-60"
              >
                {timezoneOptions.map((tz) => (
                  <option key={tz} value={tz}>
                    {tz}
                  </option>
                ))}
              </select>
            </div>
          </div>
        </div>

        {/* Save Button */}
        <div className="flex justify-end">
          <button
            type="submit"
            disabled={loading || initializing}
            className="px-8 py-3 bg-blue-600 hover:bg-blue-700 text-white rounded-2xl font-semibold text-xs sm:text-sm shadow-md shadow-blue-500/25 active:scale-95 transition-all flex items-center gap-2 disabled:opacity-50"
          >
            {loading ? <Loader size={16} className="animate-spin" /> : <Save size={16} />}
            <span>{loading ? 'Saving Changes...' : 'Save Profile Changes'}</span>
          </button>
        </div>
      </form>

      {/* Telegram & Notification Preferences */}
      <div className="bg-white rounded-3xl border border-slate-200/80 shadow-md p-6 sm:p-8 space-y-5">
        <div className="flex items-center justify-between gap-3 pb-4 border-b border-slate-100">
          <div className="flex items-center gap-2">
            <BellRing size={18} className="text-blue-600" />
            <h2 className="text-base font-bold text-slate-900">Telegram &amp; Reminder Preferences</h2>
          </div>
          <span
            className={`px-3 py-1 rounded-full text-xs font-semibold ${
              telegramConnected ? 'bg-emerald-50 text-emerald-700' : 'bg-slate-100 text-slate-600'
            }`}
          >
            {telegramConnected ? 'Connected' : 'Not connected'}
          </span>
        </div>

        {!telegramConnected ? (
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
            <p className="text-xs sm:text-sm text-slate-600">
              Connect your private Telegram chat to schedule medication or follow-up reminders when you ask.
            </p>
            <button
              type="button"
              disabled={connectingTg || initializing}
              onClick={handleConnectTelegram}
              className="px-5 py-2.5 bg-blue-600 hover:bg-blue-700 text-white rounded-xl text-xs font-semibold flex items-center gap-2 self-start sm:self-auto shrink-0 disabled:opacity-50"
            >
              {connectingTg ? <Loader size={14} className="animate-spin" /> : <Send size={14} />}
              <span>{connectingTg ? 'Opening...' : 'Connect Telegram'}</span>
            </button>
          </div>
        ) : (
          <div className="space-y-4">
            <label className="flex items-start gap-3 text-xs sm:text-sm text-slate-700 cursor-pointer">
              <input
                type="checkbox"
                checked={autoCheckin}
                disabled={togglingCheckin || initializing}
                onChange={(e) => handleToggleAutoCheckin(e.target.checked)}
                className="mt-1 h-4 w-4 rounded border-slate-300 text-blue-600 focus:ring-blue-600"
              />
              <span>
                Ask how I’m feeling on Telegram 24 hours after each new consultation (off by default — reminders only run when you explicitly schedule them).
              </span>
            </label>
            <div className="text-xs text-slate-500">
              Manage or cancel scheduled alerts in{' '}
              <Link to="/reminders" className="text-blue-600 font-semibold hover:underline">
                Telegram reminders
              </Link>{' '}
              or send <code className="text-slate-800">/pause</code> in Telegram.
            </div>
          </div>
        )}
      </div>

      {/* Security / Privacy Banner */}
      <div className="p-4 bg-slate-50 rounded-2xl border border-slate-200/70 flex items-start gap-3 text-xs text-slate-500 leading-relaxed">
        <ShieldCheck size={18} className="text-blue-600 flex-shrink-0 mt-0.5" />
        <p>
          Your account credentials, consultation history, and notification preferences are stored securely in your Supabase account. We do not sell your personal data.
        </p>
      </div>

      {/* Danger Zone: Delete All My Data */}
      <div className="bg-white rounded-3xl border border-red-200/80 shadow-sm p-6 sm:p-8 mb-8 space-y-4">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
          <div>
            <h2 className="text-base font-bold text-red-700">Delete All My Data</h2>
            <p className="text-xs text-slate-600 mt-1">
              Permanently erase all your uploaded pharmacy bills, consultation records, reminders, and Telegram link. You can also run{' '}
              <code className="text-slate-800">/delete_my_data</code> in Telegram.
            </p>
          </div>
          {!confirmDeleteOpen ? (
            <button
              type="button"
              onClick={() => setConfirmDeleteOpen(true)}
              className="px-5 py-2.5 bg-red-50 hover:bg-red-100 text-red-700 border border-red-200 rounded-xl text-xs font-semibold flex items-center gap-2 self-start sm:self-auto shrink-0"
            >
              <Trash2 size={14} />
              <span>Delete All My Data</span>
            </button>
          ) : (
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => setConfirmDeleteOpen(false)}
                className="px-4 py-2 bg-slate-100 hover:bg-slate-200 text-slate-700 rounded-xl text-xs font-semibold"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={deletingAll}
                onClick={async () => {
                  setDeletingAll(true);
                  try {
                    await pharmacyService.deleteAllUserData();
                    try {
                      localStorage.removeItem(`medly_insights_chat_${user?.id}`);
                    } catch {
                      /* Storage may be disabled. */
                    }
                    await signOut();
                    navigate('/');
                  } catch {
                    setMessage({ type: 'error', text: 'Failed to delete all user data. Please try again.' });
                    setDeletingAll(false);
                  }
                }}
                className="px-4 py-2 bg-red-600 hover:bg-red-700 text-white rounded-xl text-xs font-semibold flex items-center gap-1.5 disabled:opacity-50"
              >
                {deletingAll ? <Loader size={13} className="animate-spin" /> : <Trash2 size={13} />}
                <span>{deletingAll ? 'Deleting...' : 'Confirm Permanent Delete'}</span>
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};

export default Profile;
