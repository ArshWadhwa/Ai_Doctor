import React, { useEffect, useRef, useState } from 'react';
import { Link, NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom';
import {
  Activity, ArrowUpRight, CalendarDays, Check, ChevronDown, CircleUserRound,
  Headphones, History, LayoutGrid, LogOut, Menu, Palette, ReceiptText, Settings, Stethoscope, X
} from 'lucide-react';
import { useAuth } from '../contexts/AuthContext';
import { getTelegramLink } from '../services/api';
import { profileService, supabase } from '../services/database';

const pages = [
  { path: '/dashboard', label: 'Dashboard', icon: LayoutGrid },
  { path: '/consultation', label: 'New consultation', icon: Stethoscope },
  { path: '/consultation-history', label: 'History', icon: History },
  { path: '/health-insights', label: 'Health insights', icon: Activity },
  { path: '/bills', label: 'Pharmacy bills', icon: ReceiptText },
];
const themes = { bloom: 'Blue bloom', tide: 'Mint tide', dusk: 'Violet dusk' };
type Theme = keyof typeof themes;

function readTheme(): Theme {
  try {
    const saved = localStorage.getItem('medly-theme');
    if (saved === 'tide' || saved === 'dusk') return saved;
  } catch { /* Preferences can be unavailable in private browsing. */ }
  return 'bloom';
}
export function ThemeProvider({ children }: React.PropsWithChildren) {
  const [theme, setTheme] = useState(readTheme);
  const dialog = useRef<HTMLDialogElement>(null);
  return (
    <div className="medly" data-theme={theme}>
      <ThemeContext.Provider value={() => dialog.current?.showModal()}>
        {children}
      </ThemeContext.Provider>
      <dialog ref={dialog} className="theme-dialog" aria-labelledby="theme-title">
        <div className="panel-title">
          <h2 id="theme-title">Choose a theme</h2>
          <button className="icon-btn" aria-label="Close themes" onClick={() => dialog.current?.close()}><X size={20} /></button>
        </div>
        <p>Personalize Medly on this device.</p>
        <div className="theme-options">
          {(Object.keys(themes) as Theme[]).map(key => (
            <button key={key} data-theme={key} aria-pressed={theme === key} onClick={() => {
              setTheme(key);
              try { localStorage.setItem('medly-theme', key); } catch { /* Keep tab preference. */ }
              dialog.current?.close();
            }}>
              <span className="theme-art" />
              <strong>{themes[key]} {theme === key && <Check size={16} />}</strong>
            </button>
          ))}
        </div>
      </dialog>
    </div>
  );
}
const ThemeContext = React.createContext<() => void>(() => {});
export const Brand = () => <Link to="/" className="medly-logo"><span aria-hidden="true" />Medly</Link>;
export type WorkspaceContext = { name: string; setName: (name: string) => void };

export default function Workspace() {
  const { user, signOut } = useAuth();
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const [name, setName] = useState('');
  const [linkStatus, setLinkStatus] = useState<'idle' | 'loading' | 'error'>('idle');
  const connectTelegram = async () => {
    setLinkStatus('loading');
    try {
      const url = await getTelegramLink();
      setLinkStatus('idle');
      window.location.assign(url);
    } catch {
      setLinkStatus('error');
    }
  };
  const [open, setOpen] = useState(false);
  const drawer = useRef<HTMLDialogElement>(null);
  const support = useRef<HTMLDialogElement>(null);
  const account = useRef<HTMLDivElement>(null);
  const showThemes = React.useContext(ThemeContext);
  const fallback = String(user?.user_metadata?.full_name || user?.email?.split('@')[0] || 'User');
  const display = name || fallback;
  const initials = display.trim().split(/\s+/).slice(0, 2).map(part => part[0]).join('').toUpperCase();

  useEffect(() => {
    if (!user?.id) return;
    let current = true;
    // Profile edits live in users. Older accounts may only have a profiles row.
    async function loadName(id: string) {
      const { data } = await supabase.from('users').select('first_name,last_name').eq('id', id).maybeSingle();
      let fullName = [data?.first_name, data?.last_name].filter(Boolean).join(' ').trim();
      if (!fullName) {
        const profile = await profileService.getProfile(id);
        fullName = profile.data?.full_name?.trim() || '';
      }
      if (current) setName(fullName);
    }
    loadName(user.id).catch(() => { /* Auth metadata is available offline. */ });
    return () => { current = false; };
  }, [user?.id]);

  useEffect(() => {
    drawer.current?.close();
    setOpen(false);
    window.scrollTo(0, 0);
  }, [pathname]);

  useEffect(() => {
    if (!open) return;
    const dismiss = (e: Event) => { if (!account.current?.contains(e.target as Node)) setOpen(false); };
    const escape = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false); };
    document.addEventListener('pointerdown', dismiss);
    document.addEventListener('focusin', dismiss);
    document.addEventListener('keydown', escape);
    return () => {
      document.removeEventListener('pointerdown', dismiss);
      document.removeEventListener('focusin', dismiss);
      document.removeEventListener('keydown', escape);
    };
  }, [open]);

  const logout = async () => {
    const { error } = await signOut();
    if (!error) navigate('/');
  };

  const navigation = (
    <>
      <div className="rail-brand">
        <Brand />
        <button className="mobile-only icon-btn" aria-label="Close menu" onClick={() => drawer.current?.close()}><X size={20} /></button>
      </div>
      <nav aria-label="Workspace">
        {pages.map(({ path, label, icon: Icon }) => (
          <NavLink key={path} to={path} onClick={() => drawer.current?.close()}>
            <Icon size={19} aria-hidden="true" />{label}
            {path === '/health-insights' && <span className="rail-tag" aria-hidden="true">AI</span>}
          </NavLink>
        ))}
        <button aria-haspopup="dialog" onClick={() => { drawer.current?.close(); showThemes(); }}>
          <Palette size={19} />Themes
        </button>
      </nav>
      <section className="telegram-card" aria-label="Medly on Telegram">
        <svg viewBox="0 0 190 58" aria-hidden="true">
          <path d="M-6 26C15 9 46 56 75 43C94 34 76 16 64 29S74 64 119 30"
            stroke="currentColor" strokeWidth="1.4" strokeDasharray="3 5" strokeLinecap="round" fill="none" opacity=".65" />
          <path fill="currentColor" d="M111 23 167 4 154 48 137 35 129 42 126 29Z" />
          <path fill="white" opacity=".85" d="m126 29 33-19-25 22-5 10Z" />
          <path fill="var(--deep)" d="m129 42 5-10 4 3Z" />
          <path d="M31 4v10m-5-5h10m139 23v7m-3.5-3.5h7" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" opacity=".5" />
        </svg>
        <h2>Medly on Telegram</h2>
        <p>Get reminders and check in from your chat.</p>
        <div className="rail-actions">
          <button disabled={linkStatus === 'loading'} onClick={connectTelegram} aria-label="Connect Telegram">
            {linkStatus === 'loading' ? 'Linking…' : 'Connect'} <ArrowUpRight size={14} />
          </button>
          <a href="https://web.telegram.org/k/#@MedlyHealthBot" target="_blank" rel="noreferrer"
            aria-label="Open Telegram in web">Web <ArrowUpRight size={13} /></a>
        </div>
        {linkStatus === 'error' && <p role="alert">Couldn’t connect. Try again.</p>}
      </section>
      <nav className="rail-footer" aria-label="Account and help">
        <NavLink to="/profile" onClick={() => drawer.current?.close()}><Settings size={19} />Profile settings</NavLink>
        <button aria-haspopup="dialog" onClick={() => { drawer.current?.close(); support.current?.showModal(); }}>
          <Headphones size={19} />Help &amp; support
        </button>
        <button className="logout" onClick={logout}><LogOut size={19} />Sign out</button>
      </nav>
    </>
  );
  return (
    <div className="workspace">
      <aside className="rail">{navigation}</aside>
      <dialog ref={drawer} className="rail mobile-drawer" aria-label="Menu"
        onClick={e => { if (e.target === drawer.current && e.clientX > drawer.current.offsetWidth) drawer.current.close(); }}>
        {navigation}
      </dialog>
      <dialog className="theme-dialog rail-dialog" ref={support} aria-labelledby="help-title">
        <div className="panel-title">
          <h2 id="help-title">Help &amp; support</h2>
          <button className="icon-btn" aria-label="Close help" onClick={() => support.current?.close()}><X size={18} /></button>
        </div>
        <details open><summary>How do I set a follow-up?</summary>
          <p>Open History, select a consultation and choose Doctor follow-up. Pick a date and time, then confirm the Telegram reminder.</p>
        </details>
        <details><summary>Where can I manage reminders?</summary>
          <p>Open Telegram reminders on the dashboard to cancel an alert or review activity. In the bot, send /reminders to see upcoming alerts.</p>
        </details>
        <details><summary>How do I change my profile or theme?</summary>
          <p>Use Profile settings to update your details. Choose Themes to change the colors on this device.</p>
        </details>
      </dialog>
      <div className="workspace-body">
        <header className="workspace-bar">
          <button className="mobile-only icon-btn" aria-label="Open menu" onClick={() => drawer.current?.showModal()}><Menu size={22} /></button>
          <h1>{pathname === '/profile' ? 'My profile' : pages.find(p => p.path === pathname)?.label}</h1>
          <div className="bar-date"><CalendarDays size={17} />{new Date().toLocaleDateString('en-US', { weekday:'long', month:'short', day:'numeric', year:'numeric' })}</div>
          <div className="account" ref={account}>
            <button aria-expanded={open} aria-label="Account menu" onClick={() => setOpen(!open)}>
              <span className="avatar">{initials}</span><b>{display}</b><ChevronDown size={16} />
            </button>
            {open && <div className="account-options">
              <Link to="/profile" onClick={() => setOpen(false)}><CircleUserRound size={17} />My profile</Link>
              <button onClick={() => { setOpen(false); showThemes(); }}><Palette size={17} />Themes</button>
              <button onClick={logout}><LogOut size={17} />Sign out</button>
            </div>}
          </div>
        </header>
        <Outlet context={{ name: display, setName }} />
      </div>
    </div>
  );
}
