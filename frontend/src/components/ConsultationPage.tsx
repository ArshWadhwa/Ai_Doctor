import ReminderPanel from './ReminderPanel';
import React, { useState, useRef } from 'react';
import { Link, useSearchParams, useLocation } from 'react-router-dom';
import { useAuth } from '../contexts/AuthContext';
import { AsklepiosCross } from './BrandElements';
import { consultationService as dbConsultationService } from '../services/database';
import { Mic, MicOff, Upload, X, Play, Pause, Loader, CheckCircle2, Volume2, AlertCircle, FileText, ShieldCheck, RotateCcw } from 'lucide-react';
import { consultationService, type ConsultationResult } from '../services/api';

const ConsultationPage: React.FC = () => {
  const { user } = useAuth();
  const [isRecording, setIsRecording] = useState(false);
  const [recordingSeconds, setRecordingSeconds] = useState(0);
  const [audioBlob, setAudioBlob] = useState<Blob | null>(null);
  const [selectedImage, setSelectedImage] = useState<File | null>(null);
  const [imagePreview, setImagePreview] = useState<string | null>(null);
  const [visit, setVisit] = useState<string>();
  const [result, setResult] = useState<ConsultationResult | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [loadingAudio, setLoadingAudio] = useState(false);
  const audioUrl = useRef<string | undefined>(undefined);
  const [isPlayingAudio, setIsPlayingAudio] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { state } = useLocation();
  const [textSymptoms, setTextSymptoms] = useState<string>(() => typeof state?.symptoms === 'string' ? state.symptoms : '');

  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const timerRef = useRef<NodeJS.Timeout | null>(null);

  React.useEffect(() => () => {
    if (audioUrl.current) URL.revokeObjectURL(audioUrl.current);
    const recorder = mediaRecorderRef.current;
    if (recorder) {
      recorder.onstop = null;
      recorder.stream.getTracks().forEach(track => track.stop());
    }
    if (timerRef.current) clearInterval(timerRef.current);
  }, []);

  const [params] = useSearchParams();
  const mode = params.get('mode');

  React.useEffect(() => {
    if (mode !== 'voice' && mode !== 'image') return;
    const frame = requestAnimationFrame(() => {
      const button = document.getElementById('attach-' + mode);
      button?.focus({ preventScroll: true });
      button?.scrollIntoView({ block: 'nearest' });
    });
    return () => cancelAnimationFrame(frame);
  }, [mode]);

  const startRecording = async () => {
    try {
      setError(null);
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mediaRecorder = new MediaRecorder(stream);
      mediaRecorderRef.current = mediaRecorder;

      const chunks: Blob[] = [];
      mediaRecorder.ondataavailable = (event) => {
        chunks.push(event.data);
      };

      mediaRecorder.onstop = () => {
        const blob = new Blob(chunks, { type: mediaRecorder.mimeType || chunks[0]?.type });
        setAudioBlob(blob);
        stream.getTracks().forEach(track => track.stop());
        if (timerRef.current) clearInterval(timerRef.current);
      };

      setRecordingSeconds(0);
      timerRef.current = setInterval(() => {
        setRecordingSeconds(prev => prev + 1);
      }, 1000);

      mediaRecorder.start();
      setIsRecording(true);
    } catch (err) {
      setError('Failed to access microphone. Please check your browser audio permissions.');
    }
  };

  const stopRecording = () => {
    if (mediaRecorderRef.current && isRecording) {
      mediaRecorderRef.current.stop();
      setIsRecording(false);
      if (timerRef.current) clearInterval(timerRef.current);
    }
  };

  const handleImageUpload = (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (file) {
      setSelectedImage(file);
      const reader = new FileReader();
      reader.onload = (e) => {
        setImagePreview(e.target?.result as string);
      };
      reader.readAsDataURL(file);
    }
  };

  const removeImage = () => {
    setSelectedImage(null);
    setImagePreview(null);
    if (fileInputRef.current) {
      fileInputRef.current.value = '';
    }
  };

  const handleSubmit = async () => {
    if (!audioBlob && !selectedImage && !textSymptoms.trim()) {
      setError('Please provide symptoms via voice recording, clinical text, or medical imaging.');
      return;
    }

    setIsLoading(true);
    setError(null);

    try {
      const response = await consultationService.medicalConsultation(
        selectedImage,
        audioBlob,
        textSymptoms
      );

      setResult(response);

      // Save to Supabase database
      const consultationData = {
        user_id: user?.id ?? 'guest',
        consultation_type: (selectedImage && (audioBlob || textSymptoms)
          ? 'combined'
          : selectedImage
            ? 'image'
            : 'voice') as 'combined' | 'image' | 'voice',
        transcription: response.transcription || (textSymptoms ? textSymptoms : null),
        analysis: response.analysis || null,
        audio_url: response.audio_url || null,
        image_url: null,
        status: 'completed' as const
      };

      const saved = await dbConsultationService.createConsultation(consultationData);
      setVisit(saved.data?.id);
      if (saved.error) setError('Your summary is ready, but it could not be saved to history.');
    } catch {
      setError('We couldn’t prepare your summary. Please try again.');
    } finally {
      setIsLoading(false);
    }
  };

  const playAudio = async () => {
    const player = audioRef.current;
    if (!player || !result || loadingAudio || result.is_emergency) return;
    if (!player.paused) {
      player.pause();
      return;
    }
    try {
      if (!audioUrl.current) {
        setLoadingAudio(true);
        const blob = await consultationService.textToSpeech(result.analysis);
        if (player !== audioRef.current) return;
        audioUrl.current = URL.createObjectURL(blob);
        player.src = audioUrl.current;
      }
      await player.play();
    } catch {
      if (player === audioRef.current) setError('Could not play the audio. Please try again.');
    } finally {
      if (player === audioRef.current) setLoadingAudio(false);
    }
  };

  const resetConsultation = () => {
    if (audioUrl.current) URL.revokeObjectURL(audioUrl.current);
    audioUrl.current = undefined;
    setLoadingAudio(false);
    setIsPlayingAudio(false);
    setAudioBlob(null);
    setSelectedImage(null);
    setImagePreview(null);
    setResult(null);
    setVisit(undefined);
    setError(null);
    setTextSymptoms('');
    setRecordingSeconds(0);
    if (fileInputRef.current) {
      fileInputRef.current.value = '';
    }
  };

  const formatSeconds = (sec: number) => {
    const mins = Math.floor(sec / 60);
    const remaining = sec % 60;
    return `${mins.toString().padStart(2, '0')}:${remaining.toString().padStart(2, '0')}`;
  };

  return (
    <div className="subpage consultationpage">

        {/* Main Consultation Card */}
        <main className="bg-white rounded-3xl sm:rounded-[36px] border border-slate-200/80 shadow-xl p-5 sm:p-8 relative">

          {error && (
            <div className="mb-6 p-4 bg-red-50 border border-red-200 rounded-2xl flex items-center gap-3 text-red-700 text-xs sm:text-sm animate-in fade-in">
              <AlertCircle size={18} className="flex-shrink-0 text-red-500" />
              <p>{error}</p>
            </div>
          )}

          {!result ? (
            <div className="space-y-6">
              <div>
                <h2 className="section-heading">How are you feeling?</h2>
                <p className="text-sm text-slate-600 mt-1">Write a note, record your symptoms or add an image. You can combine them.</p>
              </div>
              {/* Text Description Box */}
              <div className="p-6 rounded-3xl bg-slate-50 border border-slate-200/80">
                <div className="flex items-center justify-between mb-3">
                  <div className="flex items-center gap-2.5">
                    <div className="w-8 h-8 rounded-xl bg-white border border-slate-200 flex items-center justify-center text-blue-600">
                      <FileText size={16} />
                    </div>
                    <div>
                      <h3 className="text-sm font-bold text-slate-900">Symptoms</h3>
                      <p className="text-[11px] text-slate-500">When did it start? How does it feel?</p>
                    </div>
                  </div>

                </div>

                <textarea
                  aria-label="Symptoms" maxLength={4000}
                  value={textSymptoms}
                  onChange={(e) => setTextSymptoms(e.target.value)}
                  placeholder="e.g. Sharp pain in lower right abdomen starting 4 hours ago, accompanied by low-grade fever and mild nausea..."
                  rows={4}
                  className="w-full px-4 py-3 bg-white border border-slate-200 rounded-2xl text-xs sm:text-sm text-slate-900 placeholder-slate-400 focus:outline-none focus:ring-2 focus:ring-blue-600 transition-all resize-none"
                />
              </div>

              {/* Two Column Grid: Voice & Image Upload */}
              <div className="grid grid-cols-1 md:grid-cols-2 gap-6">

                {/* Voice Recording Box */}
                <div className={`attachment voice ${mode === 'voice' ? 'chosen' : ''}`}>
                  <div>
                    <div className="flex items-center justify-between mb-4">
                      <div className="flex items-center gap-2.5">
                        <span className="action-art voice" aria-hidden="true" />
                        <div>
                          <h3 className="text-sm font-bold text-slate-900">Voice note</h3>
                          <p className="text-[11px] text-slate-500">Describe your symptoms</p>
                        </div>
                      </div>
                      {isRecording && (
                        <span className="px-2 py-0.5 bg-red-100 text-red-700 text-xs font-mono font-bold rounded-full animate-pulse flex items-center gap-1">
                          <span className="w-2 h-2 rounded-full bg-red-600" />
                          {formatSeconds(recordingSeconds)}
                        </span>
                      )}
                    </div>

                    {!audioBlob ? (
                      <div className="py-4 text-center">
                        {isRecording ? (
                          <div className="space-y-4">
                            {/* Visual Waveform Simulation */}
                            <div className="h-16 bg-white rounded-2xl border border-slate-200 p-3 flex items-center justify-center gap-1">
                              {[35, 70, 45, 90, 60, 40, 85, 95, 65, 40, 80, 50, 75, 90, 40].map((h, i) => (
                                <div
                                  key={i}
                                  className="w-1.5 bg-red-500 rounded-full animate-pulse"
                                  style={{
                                    height: `${Math.min(h, 90)}%`,
                                    animationDuration: `${0.4 + (i % 5) * 0.15}s`
                                  }}
                                />
                              ))}
                            </div>
                            <button
                              onClick={stopRecording}
                              className="w-full py-3 px-4 bg-red-600 hover:bg-red-700 text-white rounded-xl font-semibold text-xs flex items-center justify-center gap-2 shadow-md shadow-red-500/20 active:scale-95 transition-all"
                            >
                              <MicOff size={16} />
                              <span>Stop Recording ({formatSeconds(recordingSeconds)})</span>
                            </button>
                          </div>
                        ) : (
                          <div className="space-y-3">
                            <button
                              id="attach-voice"
                              onClick={startRecording}
                              disabled={isLoading}
                              className="w-full py-4 px-4 bg-white hover:bg-blue-50 border border-slate-200/80 hover:border-blue-300 text-slate-800 hover:text-blue-700 rounded-2xl font-semibold text-xs flex items-center justify-center gap-2 shadow-sm transition-all active:scale-95"
                            >
                              <Mic size={18} className="text-blue-600" />
                              <span>Record voice</span>
                            </button>
                            <p className="text-[11px] text-slate-400">Speak clearly near your microphone</p>
                          </div>
                        )}
                      </div>
                    ) : (
                      <div className="p-4 bg-white rounded-2xl border border-emerald-200 flex items-center justify-between">
                        <div className="flex items-center gap-2 text-emerald-700 text-xs font-semibold">
                          <CheckCircle2 size={16} />
                          <span>Voice Recording Saved</span>
                        </div>
                        <button
                          onClick={() => setAudioBlob(null)}
                          className="text-xs text-red-600 hover:underline font-medium"
                        >
                          Re-record
                        </button>
                      </div>
                    )}
                  </div>
                </div>

                {/* Medical Scan Dropzone */}
                <div className={`attachment photo ${mode === 'image' ? 'chosen' : ''}`}>
                  <div>
                    <div className="flex items-center justify-between mb-4">
                      <div className="flex items-center gap-2.5">
                        <span className="action-art photo" aria-hidden="true" />
                        <div>
                          <h3 className="text-sm font-bold text-slate-900">Medical image</h3>
                          <p className="text-[11px] text-slate-500">Add a photo or scan</p>
                        </div>
                      </div>
                    </div>

                    {!imagePreview ? (
                      <button id="attach-image" type="button"
                        onClick={() => fileInputRef.current?.click()}
                        className="w-full border-2 border-dashed border-slate-200 hover:border-blue-400 bg-white hover:bg-blue-50/40 rounded-2xl p-6 text-center cursor-pointer transition-all group"
                      >
                        <Upload size={24} className="mx-auto text-slate-400 group-hover:text-blue-600 mb-2 transition-colors" />
                        <p className="text-xs font-bold text-slate-800">Choose an image</p>
                        <p className="text-[11px] text-slate-400 mt-0.5">PNG or JPG</p>
                      </button>
                    ) : (
                      <div className="relative rounded-2xl overflow-hidden border border-slate-200 bg-slate-900">
                        <img
                          src={imagePreview}
                          alt="Medical scan preview"
                          className="w-full h-36 object-contain"
                        />
                        <button
                          onClick={removeImage}
                          className="absolute top-2 right-2 p-1.5 rounded-full bg-slate-900/80 text-white hover:bg-red-600 transition-colors"
                          title="Remove Scan"
                        >
                          <X size={14} />
                        </button>
                      </div>
                    )}

                    <input
                      ref={fileInputRef}
                      type="file"
                      accept="image/jpeg,image/png,image/webp"
                      onChange={handleImageUpload}
                      className="hidden"
                    />
                  </div>
                </div>

              </div>

              {/* Submit CTA */}
              <div className="pt-4 flex flex-col items-center">
                <button
                  onClick={handleSubmit}
                  disabled={isLoading || isRecording || (!audioBlob && !selectedImage && !textSymptoms.trim())}
                  className="w-full sm:w-auto sm:min-w-[270px] py-4 px-8 bg-blue-600 hover:bg-blue-700 active:scale-95 disabled:opacity-40 disabled:pointer-events-none text-white font-semibold text-sm sm:text-base rounded-2xl shadow-lg shadow-blue-500/25 transition-all flex items-center justify-center gap-2.5"
                >
                  {isLoading ? (
                    <>
                      <Loader size={18} className="animate-spin" />
                      <span>Preparing your summary…</span>
                    </>
                  ) : (
                    <>
                      <AsklepiosCross size={18} color="#ffffff" />
                      <span>Get AI summary</span>
                    </>
                  )}
                </button>
                <p className="text-[11px] text-slate-400 mt-2">
                  AI summaries can contain errors. Discuss medical decisions with a clinician.
                </p>
              </div>
            </div>
          ) : (
            /* Results View */
            <div className="space-y-8 animate-in fade-in duration-300">
              <div className="flex items-center justify-between pb-6 border-b border-slate-100">
                <div className="flex items-center gap-3">
                  <div className="w-10 h-10 rounded-2xl bg-blue-50 text-blue-600 flex items-center justify-center">
                    <CheckCircle2 size={22} />
                  </div>
                  <div>
                    <h2 className="text-xl font-bold text-slate-950">Consultation summary</h2>
                    <p className="text-xs text-slate-500">Prepared by Medly AI</p>
                  </div>
                </div>

                <button
                  onClick={resetConsultation}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl border border-slate-200 text-xs font-semibold text-slate-700 hover:bg-slate-50 transition-colors"
                >
                  <RotateCcw size={14} />
                  <span>New Session</span>
                </button>
              </div>

              {/* Patient Symptom Transcript */}
              {result.transcription && (
                <div className="p-5 rounded-2xl bg-slate-50 border border-slate-200/80">
                  <span className="text-[11px] font-bold uppercase tracking-wider text-slate-400 block mb-1">
                    Patient Input & Transcription
                  </span>
                  <p className="text-xs sm:text-sm text-slate-800 italic leading-relaxed">
                    "{result.transcription}"
                  </p>
                </div>
              )}

              {/* Primary Assessment / Emergency Banner */}
              {result.is_emergency ? (
                <div className="p-6 sm:p-8 rounded-3xl bg-red-50/90 border-2 border-red-300 shadow-sm">
                  <div className="flex flex-wrap items-center justify-between gap-2 mb-4">
                    <span className="text-xs font-bold uppercase tracking-wider text-red-700 flex items-center gap-1.5">
                      <AlertCircle size={16} className="text-red-600" />
                      Urgent Emergency Advisory
                    </span>
                    <span className="px-3 py-1 rounded-full text-xs font-bold bg-red-600 text-white shadow-sm">
                      Immediate Action Recommended
                    </span>
                  </div>

                  <div className="text-slate-900 text-sm sm:text-base leading-relaxed whitespace-pre-line font-medium mb-6">
                    {result.analysis}
                  </div>

                  {/* Informational Helplines (Labeled, No auto-dial) */}
                  <div className="pt-4 border-t border-red-200/80 flex flex-wrap items-center gap-3">
                    <span className="text-xs font-semibold text-slate-700">Official Helplines:</span>
                    <div className="px-3 py-1.5 rounded-xl bg-white border border-red-200 text-xs font-bold text-red-700 shadow-xs">
                      National Emergency: <span className="text-red-900 text-sm">112</span>
                    </div>
                    {result.red_flag_category === 'self_harm' && (
                      <div className="px-3 py-1.5 rounded-xl bg-white border border-red-200 text-xs font-bold text-red-700 shadow-xs">
                        Tele-MANAS (Mental Health): <span className="text-red-900 text-sm">14416</span> (or 1800-89-14416)
                      </div>
                    )}
                  </div>
                </div>
              ) : (
                <div className="p-6 sm:p-8 rounded-3xl bg-blue-50/60 border border-blue-200/80">
                  <div className="flex items-center justify-between mb-4">
                    <span className="text-xs font-bold uppercase tracking-wider text-blue-700">
                      Clinical Differential Assessment
                    </span>
                    <span className="px-2.5 py-0.5 rounded-full text-xs font-semibold bg-blue-600 text-white">
                      Diagnostic Analysis Complete
                    </span>
                  </div>

                  <div className="text-slate-900 text-sm sm:text-base leading-relaxed whitespace-pre-line font-normal">
                    {result.analysis?.replace(/\*\*/g, '').replace(/\*/g, '')}
                  </div>
                </div>
              )}

              {/* AI Doctor Spoken Audio Playback (Suppressed during emergencies) */}
              {!result.is_emergency && visit && <ReminderPanel visit={visit} />}
              {!result.is_emergency && result.analysis && (
                <div className="p-6 rounded-2xl bg-slate-50 border border-slate-200/80 flex flex-col sm:flex-row items-center justify-between gap-4">
                  <div className="flex items-center gap-3">
                    <div className="w-10 h-10 rounded-xl bg-blue-600 text-white flex items-center justify-center shadow-md shadow-blue-500/20">
                      <Volume2 size={20} />
                    </div>
                    <div>
                      <h4 className="text-sm font-bold text-slate-900">Spoken summary</h4>
                      <p className="text-xs text-slate-500">Audio playback of clinical insights</p>
                    </div>
                  </div>

                  <button
                    onClick={playAudio} disabled={loadingAudio}
                    className="px-6 py-2.5 bg-blue-600 hover:bg-blue-700 text-white rounded-xl font-semibold text-xs flex items-center gap-2 shadow-sm transition-all"
                  >
                    {isPlayingAudio ? <Pause size={14} /> : <Play size={14} />}
                    <span>{loadingAudio ? 'Preparing…' : isPlayingAudio ? 'Pause' : 'Listen to summary'}</span>
                  </button>

                  <audio
                    ref={audioRef}
                    onPlay={() => setIsPlayingAudio(true)}
                    onEnded={() => setIsPlayingAudio(false)}
                    onPause={() => setIsPlayingAudio(false)}
                  />
                </div>
              )}

              {/* Next Steps Buttons */}
              <div className="flex flex-col sm:flex-row items-center justify-center gap-4 pt-4">
                <button
                  onClick={resetConsultation}
                  className="w-full sm:w-auto px-8 py-3.5 bg-blue-600 hover:bg-blue-700 text-white rounded-2xl font-semibold text-sm shadow-md shadow-blue-500/20 transition-all"
                >
                  Start Another Consultation
                </button>
                <Link
                  to="/dashboard"
                  className="w-full sm:w-auto px-8 py-3.5 bg-white hover:bg-slate-50 text-slate-800 border border-slate-200 rounded-2xl font-semibold text-sm text-center transition-colors"
                >
                  Return to Dashboard
                </Link>
              </div>

              {/* Clinical Notice Box */}
              <div className="p-4 rounded-2xl bg-slate-50 border border-slate-200 text-xs text-slate-500 leading-relaxed flex items-start gap-2.5">
                <ShieldCheck size={16} className="text-blue-600 flex-shrink-0 mt-0.5" />
                <p>
                  <strong>Safety Notice:</strong> Medly is an AI Health Companion research prototype, not a medical device. It does not provide medical diagnoses, prescribe treatments, or recommend dosages. For life-threatening emergencies, contact emergency services (112) immediately.
                </p>
              </div>

            </div>
          )}

        </main>

    </div>
  );
};

export default ConsultationPage;
