import ReminderPanel from './ReminderPanel';
import React, { useState, useEffect } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { useAuth } from '../contexts/AuthContext';
import { consultationService, supabase, type Consultation } from '../services/database';
import { Mic, Upload, FileText, AlertCircle, Loader, X } from 'lucide-react';

const ConsultationHistory: React.FC = () => {
  const { user } = useAuth();
  const { state } = useLocation();
  const [consultations, setConsultations] = useState<Consultation[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selectedConsultation, setSelectedConsultation] = useState<Consultation | null>(null);

  const reportDialog = React.useRef<HTMLDialogElement>(null);
  useEffect(() => {
    if (selectedConsultation) reportDialog.current?.showModal();
  }, [selectedConsultation]);

  const [page, setPage] = useState(0);
  const [hasMore, setHasMore] = useState(false);

  useEffect(() => {
    if (!user?.id) return;
    let current = true;
    const pageSize = 12;
    setLoading(true);
    setError(null);
    consultationService.getConsultations(user.id, pageSize + 1, page * pageSize).then(({ data, error }) => {
      if (!current) return;
      if (error) throw error;
      const rows = data || [];
      setHasMore(rows.length > pageSize);
      setConsultations(prev => [...(page === 0 ? [] : prev), ...rows.slice(0, pageSize)]);
    }).catch(() => {
      if (current) setError('Failed to load consultations');
    }).finally(() => { if (current) setLoading(false); });
    return () => { current = false; };
  }, [user?.id, page]);

  useEffect(() => {
    if (!user?.id || !state?.reportId) return;
    let current = true;
    async function openReport(userId: string) {
      const { data, error } = await supabase.from('consultations').select('*')
        .eq('user_id', userId).eq('id', state.reportId).single();
      if (!current) return;
      if (error || !data) setError('This report is unavailable.');
      else setSelectedConsultation(data);
    }
    openReport(user.id).catch(() => { if (current) setError('This report is unavailable.'); });
    return () => { current = false; };
  }, [user?.id, state]);

  const getTypeIcon = (type: string) => {
    switch (type) {
      case 'voice':
        return <Mic className="w-4 h-4 text-blue-600" />;
      case 'image':
        return <Upload className="w-4 h-4 text-sky-600" />;
      case 'combined':
        return <FileText className="w-4 h-4 text-indigo-600" />;
      default:
        return <FileText className="w-4 h-4 text-blue-600" />;
    }
  };

  return (
    <div className="subpage consultationhistory">

        <div className="page-intro">
          <div>
            <h2 className="section-heading">Consultation history</h2>
            <p>Review your symptoms and AI summaries.</p>
          </div>
          <Link className="primary-btn" to="/consultation">New consultation</Link>
        </div>

        {loading && page === 0 && (
          <div className="bg-white rounded-3xl p-12 text-center border border-slate-200 shadow-sm">
            <Loader className="w-10 h-10 animate-spin mx-auto mb-3 text-blue-600" />
            <p className="text-xs sm:text-sm font-semibold text-slate-700">Loading consultations…</p>
          </div>
        )}

        {error && (
          <div className="p-4 bg-red-50 border border-red-200 rounded-2xl flex items-center gap-3 text-red-700 text-xs">
            <AlertCircle size={16} className="text-red-500 flex-shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {(consultations.length > 0 || (!loading && !error)) && (
          <main className="bg-white rounded-3xl border border-slate-200/80 shadow-md divide-y divide-slate-100 overflow-hidden">
            {consultations.map((consultation) => (
              <div
                key={consultation.id}
                className="p-6 hover:bg-slate-50/70 transition-colors flex flex-col md:flex-row md:items-center justify-between gap-4"
              >
                <div className="flex items-start gap-4 flex-1">
                  <div className="w-10 h-10 rounded-xl bg-slate-100 flex items-center justify-center flex-shrink-0 mt-0.5">
                    {getTypeIcon(consultation.consultation_type)}
                  </div>

                  <div className="flex-1 min-w-0">
                    <div className="flex items-center gap-2 mb-1.5 flex-wrap">
                      <span className="text-xs font-bold text-slate-900">
                        {new Date(consultation.created_at).toLocaleDateString('en-US', {
                          year: 'numeric',
                          month: 'short',
                          day: 'numeric'
                        })}
                      </span>
                      <span className="text-[10px] px-2 py-0.5 rounded-full bg-slate-100 text-slate-700 font-mono capitalize">
                        {consultation.consultation_type}
                      </span>
                      <span className={`status ${consultation.status}`}>
                        {consultation.status}
                      </span>
                    </div>

                    <p className="text-xs sm:text-sm text-slate-600 line-clamp-2 leading-relaxed max-w-3xl">
                      {(consultation.analysis || consultation.transcription || 'Consultation session')?.replace(/\*\*/g, '').replace(/\*/g, '')}
                    </p>
                  </div>
                </div>

                <button
                  onClick={() => setSelectedConsultation(consultation)}
                  className="px-4 py-2 bg-slate-100 hover:bg-blue-50 text-slate-700 hover:text-blue-700 rounded-xl text-xs font-semibold transition-colors self-end md:self-center flex-shrink-0"
                >
                  View report
                </button>
              </div>
            ))}

            {consultations.length === 0 && (
              <div className="py-16 text-center">
                <div className="w-12 h-12 bg-slate-100 rounded-2xl flex items-center justify-center mx-auto mb-3 text-slate-400">
                  <FileText size={22} />
                </div>
                <h3 className="text-sm font-bold text-slate-800">No records found</h3>
                <p className="text-xs text-slate-500 mt-1 max-w-xs mx-auto">
                  Begin your first consultation to review diagnoses and recommendations here.
                </p>
                <Link
                  to="/consultation"
                  className="mt-4 inline-flex items-center gap-2 px-4 py-2 bg-blue-600 text-white rounded-xl text-xs font-semibold hover:bg-blue-700 shadow-sm"
                >
                  <Mic size={14} />
                  <span>Start Consultation</span>
                </Link>
              </div>
            )}
          </main>
        )}

        {hasMore && !error && (
          <button className="primary-btn justify-self-center" disabled={loading} onClick={() => setPage(page + 1)}>
            {loading ? 'Loading…' : 'Load more'}
          </button>
        )}

        {/* Modal: Full Report Details */}
        {selectedConsultation && (
          <dialog ref={reportDialog} aria-labelledby="report-title" onClose={() => setSelectedConsultation(null)}
            className="m-auto bg-white rounded-3xl p-6 sm:p-8 max-w-2xl w-11/12 shadow-2xl border border-slate-200 max-h-[90vh] overflow-y-auto">
              <div className="flex items-center justify-between pb-4 border-b border-slate-100 mb-6">
                <div>
                  <h3 id="report-title" className="text-lg font-bold text-slate-950">Consultation details</h3>
                  <p className="text-xs text-slate-500">
                    {new Date(selectedConsultation.created_at).toLocaleString()}
                  </p>
                </div>
                <button
                  onClick={() => reportDialog.current?.close()}
                  aria-label="Close report" className="p-1.5 text-slate-400 hover:text-slate-600 rounded-xl"
                >
                  <X size={18} />
                </button>
              </div>

              {selectedConsultation.transcription && (
                <div className="mb-6 p-4 bg-slate-50 rounded-2xl border border-slate-200/80">
                  <h4 className="text-[11px] font-bold uppercase text-slate-400 mb-1">Reported Symptoms</h4>
                  <p className="text-xs sm:text-sm text-slate-800 italic">
                    "{selectedConsultation.transcription}"
                  </p>
                </div>
              )}

              <div className="mb-6 p-5 bg-blue-50/60 border border-blue-200/80 rounded-2xl">
                <h4 className="text-[11px] font-bold uppercase text-blue-700 mb-2">AI summary</h4>
                <div className="text-xs sm:text-sm text-slate-900 whitespace-pre-line leading-relaxed">
                  {selectedConsultation.analysis?.replace(/\*\*/g, '').replace(/\*/g, '')}
                </div>
              </div>

              <ReminderPanel key={selectedConsultation.id} visit={selectedConsultation.id} />
              <div className="flex justify-end">
                <button
                  onClick={() => reportDialog.current?.close()}
                  className="px-5 py-2.5 bg-slate-900 text-white rounded-xl text-xs font-semibold hover:bg-slate-800 transition-colors"
                >
                  Close
                </button>
              </div>
          </dialog>
        )}

    </div>
  );
};

export default ConsultationHistory;