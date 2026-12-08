import React, { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Upload,
  Plus,
  Trash2,
  Search,
  Mic,
  MicOff,
  CheckCircle2,
  AlertCircle,
  Loader,
  FileText,
  Calendar,
  User,
  Pill,
  X,
  ArrowLeft,
} from 'lucide-react';
import { AsklepiosCross } from './BrandElements';
import {
  consultationService,
  pharmacyService,
  type PharmacyMedicine,
  type PharmacyRecord,
  type PharmacyScanResult,
} from '../services/api';

const PharmacyBills: React.FC = () => {
  const [records, setRecords] = useState<PharmacyRecord[]>([]);
  const [loadingRecords, setLoadingRecords] = useState(true);

  const [scanning, setScanning] = useState(false);
  const [saving, setSaving] = useState(false);
  const [scanResult, setScanResult] = useState<PharmacyScanResult | null>(null);
  const [medicines, setMedicines] = useState<PharmacyMedicine[]>([]);
  const [pharmacyName, setPharmacyName] = useState('');
  const [billDate, setBillDate] = useState('');
  const [doctorName, setDoctorName] = useState('');
  const [symptom, setSymptom] = useState('');
  const [notes, setNotes] = useState('');

  const [searchQuery, setSearchQuery] = useState('');
  const [searching, setSearching] = useState(false);
  const [searchAnswer, setSearchAnswer] = useState<string | null>(null);
  const [searchMatches, setSearchMatches] = useState<PharmacyRecord[] | null>(null);

  const [recording, setRecording] = useState(false);
  const [transcribing, setTranscribing] = useState(false);
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const audioChunksRef = useRef<Blob[]>([]);

  const [lightboxUrl, setLightboxUrl] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<{ type: 'success' | 'error'; text: string } | null>(null);

  useEffect(() => {
    loadRecords();
  }, []);

  const loadRecords = async () => {
    setLoadingRecords(true);
    try {
      const data = await pharmacyService.listRecords();
      setRecords(data);
    } catch (err) {
      console.error('Failed to load pharmacy records:', err);
    } finally {
      setLoadingRecords(false);
    }
  };

  const handleFileSelected = async (file: File | undefined) => {
    if (!file) return;
    setScanning(true);
    setFeedback(null);
    try {
      const res = await pharmacyService.scanBill(file);
      setScanResult(res);
      setPharmacyName(res.pharmacy_name || '');
      setBillDate(res.bill_date || new Date().toISOString().slice(0, 10));
      setMedicines(
        res.medicines.length > 0
          ? res.medicines
          : [{ name: '', strength: '', quantity: '' }]
      );
      setDoctorName(res.doctor_name || '');
      setSymptom(res.symptom_or_diagnosis || '');
      setNotes(res.notes || '');
      setFeedback({
        type: 'success',
        text: 'Bill scanned and auto-filled! Review the extracted details and fill in any missing fields.',
      });
    } catch (err: any) {
      setFeedback({
        type: 'error',
        text: err?.response?.data?.detail || 'Could not scan that bill image. Please try a clearer photo.',
      });
    } finally {
      setScanning(false);
    }
  };

  const updateMedicine = (idx: number, field: keyof PharmacyMedicine, value: string) => {
    setMedicines((prev) => prev.map((m, i) => (i === idx ? { ...m, [field]: value } : m)));
  };

  const addMedicineRow = () => {
    setMedicines((prev) => [...prev, { name: '', strength: '', quantity: '' }]);
  };

  const removeMedicineRow = (idx: number) => {
    setMedicines((prev) => prev.filter((_, i) => i !== idx));
  };

  const toggleVoiceNote = async () => {
    if (recording && mediaRecorderRef.current) {
      mediaRecorderRef.current.stop();
      setRecording(false);
      return;
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const recorder = new MediaRecorder(stream);
      audioChunksRef.current = [];

      recorder.ondataavailable = (e) => {
        if (e.data.size > 0) audioChunksRef.current.push(e.data);
      };

      recorder.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        const blob = new Blob(audioChunksRef.current, { type: 'audio/wav' });
        const file = new File([blob], 'note.wav', { type: 'audio/wav' });
        setTranscribing(true);
        try {
          const { transcription } = await consultationService.transcribeAudio(file);
          if (transcription) {
            setNotes((prev) => (prev ? `${prev}\n${transcription}` : transcription));
          }
        } catch {
          setFeedback({ type: 'error', text: 'Voice transcription failed. You can type your note instead.' });
        } finally {
          setTranscribing(false);
        }
      };

      mediaRecorderRef.current = recorder;
      recorder.start();
      setRecording(true);
    } catch {
      setFeedback({ type: 'error', text: 'Microphone permission denied.' });
    }
  };

  const handleSaveRecord = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!scanResult) return;
    if (!symptom.trim()) {
      setFeedback({ type: 'error', text: 'Please enter the symptom or diagnosis (e.g. Sore throat).' });
      return;
    }

    setSaving(true);
    setFeedback(null);
    try {
      const saved = await pharmacyService.saveRecord({
        doctor_name: doctorName.trim(),
        symptom_or_diagnosis: symptom.trim(),
        notes: notes.trim(),
        pharmacy_name: pharmacyName.trim(),
        bill_date: billDate,
        medicines: medicines.filter((m) => m.name.trim()),
        image_path: scanResult.image_path,
        image_data_url: scanResult.image_data_url,
      });
      setRecords((prev) => [saved, ...prev]);
      setScanResult(null);
      setFeedback({ type: 'success', text: 'Saved! You can now ask Medly on Telegram about this visit anytime.' });
    } catch (err: any) {
      setFeedback({
        type: 'error',
        text: err?.response?.data?.detail || 'Failed to save record.',
      });
    } finally {
      setSaving(false);
    }
  };

  const handleSearch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!searchQuery.trim()) {
      setSearchAnswer(null);
      setSearchMatches(null);
      return;
    }
    setSearching(true);
    try {
      const res = await pharmacyService.searchRecords(searchQuery.trim());
      setSearchAnswer(res.answer);
      setSearchMatches(res.matches);
    } catch {
      setFeedback({ type: 'error', text: 'Search failed. Please try again.' });
    } finally {
      setSearching(false);
    }
  };

  const handleDeleteRecord = async (id: string) => {
    try {
      await pharmacyService.deleteRecord(id);
      setRecords((prev) => prev.filter((r) => r.id !== id));
      if (searchMatches) {
        setSearchMatches((prev) => (prev ? prev.filter((r) => r.id !== id) : null));
      }
    } catch {
      setFeedback({ type: 'error', text: 'Could not delete record.' });
    }
  };

  const displayedRecords = searchMatches ?? records;

  return (
    <div className="min-h-screen bg-[#edf2f7] py-4 sm:py-6 px-2 sm:px-6 lg:px-8 antialiased text-slate-900 flex flex-col items-center">
      <div className="w-full max-w-[1200px] flex flex-col gap-6">
        {/* Header */}
        <header className="w-full bg-white rounded-2xl sm:rounded-3xl border border-slate-200/80 shadow-sm px-6 sm:px-8 py-4 flex items-center justify-between">
          <Link to="/dashboard" className="flex items-center gap-3 group">
            <div className="w-9 h-9 flex items-center justify-center text-slate-900 group-hover:rotate-90 transition-transform">
              <AsklepiosCross size={24} />
            </div>
            <span className="font-bold text-xl tracking-tight text-slate-900">Medly</span>
          </Link>

          <nav className="hidden md:flex items-center gap-7">
            <Link to="/dashboard" className="text-sm font-medium text-slate-600 hover:text-slate-900 transition-colors">
              Dashboard
            </Link>
            <Link to="/consultation" className="text-sm font-medium text-slate-600 hover:text-slate-900 transition-colors">
              Consultation
            </Link>
            <Link to="/bills" className="text-sm font-semibold text-blue-600 relative py-1">
              Pharmacy Bills
              <span className="absolute -bottom-1 left-0 right-0 h-0.5 bg-blue-600 rounded-full" />
            </Link>
            <Link to="/health-insights" className="text-sm font-medium text-slate-600 hover:text-slate-900 transition-colors">
              Insights
            </Link>
            <Link to="/consultation-history" className="text-sm font-medium text-slate-600 hover:text-slate-900 transition-colors">
              History
            </Link>
            <Link to="/profile" className="text-sm font-medium text-slate-600 hover:text-slate-900 transition-colors">
              Profile
            </Link>
          </nav>

          <Link
            to="/dashboard"
            className="px-4 py-2 bg-slate-100 hover:bg-slate-200 text-slate-700 rounded-xl text-xs font-semibold flex items-center gap-1.5"
          >
            <ArrowLeft size={14} />
            <span>Back</span>
          </Link>
        </header>

        {feedback && (
          <div
            className={`p-4 rounded-2xl flex items-center gap-3 text-xs sm:text-sm ${
              feedback.type === 'success'
                ? 'bg-emerald-50 text-emerald-800 border border-emerald-200'
                : 'bg-red-50 text-red-800 border border-red-200'
            }`}
          >
            {feedback.type === 'success' ? <CheckCircle2 size={16} /> : <AlertCircle size={16} />}
            <span>{feedback.text}</span>
          </div>
        )}

        {/* Step 1: Upload Bill Photo */}
        {!scanResult ? (
          <section className="bg-white rounded-3xl border border-slate-200/80 shadow-md p-6 sm:p-8">
            <div className="max-w-2xl mb-5">
              <h1 className="text-2xl font-bold text-slate-950 tracking-tight">
                Scan Pharmacy Bill & Save Visit
              </h1>
              <p className="text-xs sm:text-sm text-slate-600 mt-1">
                Upload a photo of your printed pharmacy receipt. We extract the medicines automatically, then you confirm and add the doctor &amp; symptom in seconds.
              </p>
            </div>

            <label className="border-2 border-dashed border-slate-300 hover:border-slate-500 bg-slate-50 hover:bg-slate-100/60 transition-colors rounded-2xl p-8 flex flex-col items-center justify-center cursor-pointer text-center">
              <input
                type="file"
                accept="image/jpeg,image/png,image/webp"
                className="hidden"
                disabled={scanning}
                onChange={(e) => handleFileSelected(e.target.files?.[0])}
              />
              {scanning ? (
                <>
                  <Loader size={28} className="animate-spin text-slate-700 mb-3" />
                  <p className="text-sm font-semibold text-slate-800">Running OCR on your bill...</p>
                  <p className="text-xs text-slate-500 mt-1">Extracting medicine names, strengths &amp; quantities</p>
                </>
              ) : (
                <>
                  <div className="w-12 h-12 rounded-2xl bg-slate-900 text-white flex items-center justify-center mb-3">
                    <Upload size={20} />
                  </div>
                  <p className="text-sm font-semibold text-slate-900">Click to upload pharmacy bill photo</p>
                  <p className="text-xs text-slate-500 mt-1">JPEG, PNG or WebP up to 10 MB</p>
                </>
              )}
            </label>
          </section>
        ) : (
          /* Step 2: Side-by-Side Confirmation & Consultation Context */
          <section className="bg-white rounded-3xl border border-slate-200/80 shadow-md p-6 sm:p-8">
            <div className="flex items-center justify-between pb-4 mb-6 border-b border-slate-100">
              <div>
                <h2 className="text-lg font-bold text-slate-950">Confirm Extracted Bill &amp; Add Visit Context</h2>
                <p className="text-xs text-slate-500">Fix any OCR typos on the right while checking your original bill on the left.</p>
              </div>
              <button
                type="button"
                onClick={() => setScanResult(null)}
                className="p-2 text-slate-400 hover:text-slate-700 rounded-xl hover:bg-slate-100"
              >
                <X size={18} />
              </button>
            </div>

            <form onSubmit={handleSaveRecord} className="grid grid-cols-1 lg:grid-cols-2 gap-8">
              {/* Left: Original Photo */}
              <div className="bg-slate-50 rounded-2xl border border-slate-200 p-4 flex flex-col">
                <span className="text-xs font-semibold text-slate-600 mb-2">Original Bill Photo</span>
                {scanResult.preview_url ? (
                  <img
                    src={scanResult.preview_url}
                    alt="Uploaded pharmacy bill"
                    className="w-full max-h-[520px] object-contain rounded-xl bg-white border border-slate-200"
                  />
                ) : (
                  <div className="h-64 flex items-center justify-center text-xs text-slate-400">Preview unavailable</div>
                )}
              </div>

              {/* Right: Editable OCR Fields + Consultation Context */}
              <div className="space-y-5">
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div>
                    <label className="block text-xs font-semibold text-slate-700 mb-1">Symptom or Diagnosis *</label>
                    <input
                      type="text"
                      required
                      value={symptom}
                      onChange={(e) => setSymptom(e.target.value)}
                      placeholder="e.g. Sore throat / Viral fever"
                      className="w-full px-3.5 py-2 bg-slate-50 border border-slate-200 rounded-xl text-sm focus:outline-none focus:ring-2 focus:ring-blue-600 focus:bg-white"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-semibold text-slate-700 mb-1">Doctor Name</label>
                    <input
                      type="text"
                      value={doctorName}
                      onChange={(e) => setDoctorName(e.target.value)}
                      placeholder="e.g. Dr. Sharma"
                      className="w-full px-3.5 py-2 bg-slate-50 border border-slate-200 rounded-xl text-sm focus:outline-none focus:ring-2 focus:ring-blue-600 focus:bg-white"
                    />
                  </div>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div>
                    <label className="block text-xs font-semibold text-slate-700 mb-1">Pharmacy Name</label>
                    <input
                      type="text"
                      value={pharmacyName}
                      onChange={(e) => setPharmacyName(e.target.value)}
                      placeholder="Printed pharmacy name"
                      className="w-full px-3.5 py-2 bg-slate-50 border border-slate-200 rounded-xl text-sm focus:outline-none focus:ring-2 focus:ring-blue-600 focus:bg-white"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-semibold text-slate-700 mb-1">Bill Date</label>
                    <input
                      type="date"
                      value={billDate}
                      onChange={(e) => setBillDate(e.target.value)}
                      className="w-full px-3.5 py-2 bg-slate-50 border border-slate-200 rounded-xl text-sm focus:outline-none focus:ring-2 focus:ring-blue-600 focus:bg-white"
                    />
                  </div>
                </div>

                {/* Extracted Medicines */}
                <div>
                  <div className="flex items-center justify-between mb-2">
                    <label className="text-xs font-semibold text-slate-700">Extracted Medicines</label>
                    <button
                      type="button"
                      onClick={addMedicineRow}
                      className="text-xs font-semibold text-blue-600 hover:text-blue-700 flex items-center gap-1"
                    >
                      <Plus size={14} />
                      <span>Add Row</span>
                    </button>
                  </div>
                  <div className="space-y-2">
                    {medicines.map((med, idx) => (
                      <div key={idx} className="grid grid-cols-12 gap-2 items-center">
                        <input
                          type="text"
                          value={med.name}
                          onChange={(e) => updateMedicine(idx, 'name', e.target.value)}
                          placeholder="Medicine name"
                          className="col-span-5 px-3 py-2 bg-slate-50 border border-slate-200 rounded-xl text-xs focus:outline-none focus:ring-2 focus:ring-blue-600 focus:bg-white"
                        />
                        <input
                          type="text"
                          value={med.strength}
                          onChange={(e) => updateMedicine(idx, 'strength', e.target.value)}
                          placeholder="Strength"
                          className="col-span-3 px-3 py-2 bg-slate-50 border border-slate-200 rounded-xl text-xs focus:outline-none focus:ring-2 focus:ring-blue-600 focus:bg-white"
                        />
                        <input
                          type="text"
                          value={med.quantity}
                          onChange={(e) => updateMedicine(idx, 'quantity', e.target.value)}
                          placeholder="Qty"
                          className="col-span-3 px-3 py-2 bg-slate-50 border border-slate-200 rounded-xl text-xs focus:outline-none focus:ring-2 focus:ring-blue-600 focus:bg-white"
                        />
                        <button
                          type="button"
                          onClick={() => removeMedicineRow(idx)}
                          className="col-span-1 p-1.5 text-slate-400 hover:text-red-600 flex justify-center"
                          title="Remove"
                        >
                          <Trash2 size={14} />
                        </button>
                      </div>
                    ))}
                  </div>
                </div>

                {/* Notes + Voice Note */}
                <div>
                  <div className="flex items-center justify-between mb-1">
                    <label className="text-xs font-semibold text-slate-700">How to Take / Notes (Optional)</label>
                    <button
                      type="button"
                      onClick={toggleVoiceNote}
                      disabled={transcribing}
                      className={`px-2.5 py-1 rounded-lg text-xs font-semibold flex items-center gap-1 transition-colors ${
                        recording
                          ? 'bg-red-100 text-red-700 animate-pulse'
                          : 'bg-slate-100 hover:bg-slate-200 text-slate-700'
                      }`}
                    >
                      {recording ? <MicOff size={13} /> : <Mic size={13} />}
                      <span>{transcribing ? 'Transcribing...' : recording ? 'Stop' : 'Voice Note'}</span>
                    </button>
                  </div>
                  <textarea
                    rows={3}
                    value={notes}
                    onChange={(e) => setNotes(e.target.value)}
                    placeholder="e.g. 1 tablet after dinner for 5 days, worked well"
                    className="w-full px-3.5 py-2 bg-slate-50 border border-slate-200 rounded-xl text-sm focus:outline-none focus:ring-2 focus:ring-blue-600 focus:bg-white"
                  />
                </div>

                <div className="flex justify-end gap-3 pt-2">
                  <button
                    type="button"
                    onClick={() => setScanResult(null)}
                    className="px-4 py-2.5 rounded-xl border border-slate-200 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                  >
                    Cancel
                  </button>
                  <button
                    type="submit"
                    disabled={saving}
                    className="px-6 py-2.5 bg-slate-950 hover:bg-slate-800 text-white rounded-xl text-xs font-semibold flex items-center gap-2 disabled:opacity-50"
                  >
                    {saving && <Loader size={14} className="animate-spin" />}
                    <span>{saving ? 'Saving...' : 'Confirm & Save Record'}</span>
                  </button>
                </div>
              </div>
            </form>
          </section>
        )}

        {/* Saved Consultation & Pharmacy History + Semantic Search */}
        <section className="bg-white rounded-3xl border border-slate-200/80 shadow-md p-6 sm:p-8 space-y-5">
          <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 pb-4 border-b border-slate-100">
            <div>
              <h2 className="text-lg font-bold text-slate-950">Your Saved Visits &amp; Bills</h2>
              <p className="text-xs text-slate-500">
                Search semantically by symptom (e.g. &ldquo;throat pain&rdquo; matches &ldquo;pharyngitis&rdquo; or &ldquo;sore throat&rdquo;).
              </p>
            </div>

            <form onSubmit={handleSearch} className="flex items-center gap-2 w-full md:w-96">
              <div className="relative flex-1">
                <Search size={15} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
                <input
                  type="text"
                  value={searchQuery}
                  onChange={(e) => {
                    setSearchQuery(e.target.value);
                    if (!e.target.value.trim()) {
                      setSearchAnswer(null);
                      setSearchMatches(null);
                    }
                  }}
                  placeholder="Ask e.g. throat pain, viral fever..."
                  className="w-full pl-9 pr-3 py-2 bg-slate-50 border border-slate-200 rounded-xl text-xs focus:outline-none focus:ring-2 focus:ring-blue-600 focus:bg-white"
                />
              </div>
              <button
                type="submit"
                disabled={searching}
                className="px-4 py-2 bg-slate-950 hover:bg-slate-800 text-white rounded-xl text-xs font-semibold disabled:opacity-50"
              >
                {searching ? '...' : 'Search'}
              </button>
            </form>
          </div>

          {searchAnswer && (
            <div className="p-4 bg-slate-50 border border-slate-200 rounded-2xl text-xs sm:text-sm text-slate-800 whitespace-pre-line">
              {searchAnswer}
            </div>
          )}

          {loadingRecords ? (
            <div className="py-10 text-center text-xs text-slate-500">Loading your records...</div>
          ) : displayedRecords.length === 0 ? (
            <div className="py-10 text-center text-xs text-slate-500">
              {searchMatches ? 'No matching records found in your history.' : 'No pharmacy bills saved yet. Upload your first bill above!'}
            </div>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              {displayedRecords.map((rec) => (
                <div
                  key={rec.id}
                  className="p-5 rounded-2xl border border-slate-200/80 bg-slate-50/50 flex flex-col justify-between gap-3"
                >
                  <div className="flex items-start justify-between gap-3">
                    <div>
                      <h3 className="text-sm font-bold text-slate-950">{rec.symptom_or_diagnosis}</h3>
                      <div className="flex flex-wrap items-center gap-3 text-[11px] text-slate-500 mt-1">
                        {rec.bill_date && (
                          <span className="flex items-center gap-1">
                            <Calendar size={12} /> {rec.bill_date}
                          </span>
                        )}
                        {rec.doctor_name && (
                          <span className="flex items-center gap-1">
                            <User size={12} /> {rec.doctor_name}
                          </span>
                        )}
                        {rec.pharmacy_name && (
                          <span className="flex items-center gap-1">
                            <FileText size={12} /> {rec.pharmacy_name}
                          </span>
                        )}
                      </div>
                    </div>

                    <div className="flex items-center gap-1.5">
                      {rec.preview_url && (
                        <button
                          type="button"
                          onClick={() => setLightboxUrl(rec.preview_url)}
                          className="px-2.5 py-1 bg-white border border-slate-200 rounded-lg text-[11px] font-semibold text-slate-700 hover:bg-slate-100"
                        >
                          View Bill
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => handleDeleteRecord(rec.id)}
                        className="p-1.5 text-slate-400 hover:text-red-600 rounded-lg hover:bg-red-50"
                        title="Delete record"
                      >
                        <Trash2 size={14} />
                      </button>
                    </div>
                  </div>

                  {rec.medicines && rec.medicines.length > 0 && (
                    <div className="flex flex-wrap gap-1.5">
                      {rec.medicines.map((m, i) => (
                        <span
                          key={i}
                          className="inline-flex items-center gap-1 px-2.5 py-1 bg-white border border-slate-200 rounded-lg text-[11px] font-medium text-slate-800"
                        >
                          <Pill size={11} className="text-slate-500" />
                          <span>
                            {m.name}
                            {m.strength ? ` ${m.strength}` : ''}
                            {m.quantity ? ` (${m.quantity})` : ''}
                          </span>
                        </span>
                      ))}
                    </div>
                  )}

                  {rec.notes && (
                    <p className="text-xs text-slate-600 bg-white border border-slate-200/70 rounded-xl p-2.5">
                      {rec.notes}
                    </p>
                  )}
                </div>
              ))}
            </div>
          )}
        </section>
      </div>

      {/* Bill Photo Modal */}
      {lightboxUrl && (
        <div
          className="fixed inset-0 z-50 bg-slate-950/75 flex items-center justify-center p-4"
          onClick={() => setLightboxUrl(null)}
        >
          <div className="relative max-w-3xl w-full bg-white rounded-2xl p-3" onClick={(e) => e.stopPropagation()}>
            <button
              type="button"
              onClick={() => setLightboxUrl(null)}
              className="absolute top-3 right-3 p-2 bg-slate-900 text-white rounded-full"
            >
              <X size={16} />
            </button>
            <img src={lightboxUrl} alt="Original pharmacy bill" className="w-full max-h-[80vh] object-contain rounded-xl" />
          </div>
        </div>
      )}
    </div>
  );
};

export default PharmacyBills;
