import axios from 'axios';
import { supabase } from './database';

// Smart API configuration that works both locally and in production
const getApiBaseUrl = () => {
  // Check if we're in development (localhost or local loopback)
  const isDevelopment = 
    window.location.hostname === 'localhost' || 
    window.location.hostname === '127.0.0.1' ||
    window.location.hostname === '0.0.0.0' ||
    window.location.hostname.endsWith('.local') ||
    window.location.hostname.includes('localhost');
  
  const host = window.location.hostname === '127.0.0.1' ? '127.0.0.1' : 'localhost';
  const localApiUrl = `http://${host}:8000`;
  const productionApiUrl = process.env.REACT_APP_API_BASE_URL || process.env.REACT_APP_BACKEND_URL || 'https://ai-doctor-tq5i.onrender.com';
  
  if (isDevelopment) {
    return localApiUrl;
  } else {
    return productionApiUrl;
  }
};

const API_BASE_URL = getApiBaseUrl();

// Export for use in other components
export { API_BASE_URL };

const api = axios.create({
  baseURL: API_BASE_URL,
  headers: {
    'Content-Type': 'application/json',
  },
  timeout: 60000, // 60 second timeout for large files
});

export interface ConsultationResult {
  transcription: string;
  analysis: string;
  audio_url?: string;
  is_emergency?: boolean;
  red_flag_category?: string;
}

export function recordingFilename(audio: Blob) {
  const extension: Record<string, string> = {
    'audio/webm': 'webm', 'audio/mp4': 'mp4', 'audio/ogg': 'ogg', 'audio/mpeg': 'mp3',
  };
  return 'recording.' + (extension[audio.type.split(';')[0]] || 'wav');
}

export const consultationService = {
  // Complete medical consultation with image and/or audio
  async medicalConsultation(
    image: File | null, 
    audio: Blob | null,
    textInput?: string  // ✅ ADD THIS PARAMETER
  ): Promise<ConsultationResult> {
    const formData = new FormData();
    
    if (image) {
      formData.append('image', image);
    }
    
    if (audio) {
      formData.append('audio', audio, recordingFilename(audio));
    }
    
    // ✅ ADD TEXT INPUT TO FORMDATA
    if (textInput) {
      formData.append('text_input', textInput);
    }

    formData.append('include_audio', 'false');
    const response = await api.post('/medical-consultation', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 75000,
    });
    return response.data;
  },

  // Transcribe audio only
  async transcribeAudio(audio: File): Promise<{ transcription: string }> {
    const formData = new FormData();
    formData.append('audio', audio);

    const response = await api.post('/transcribe-audio', formData, {
      headers: {
        'Content-Type': 'multipart/form-data',
      },
    });

    return response.data;
  },

  // Analyze image only
  async analyzeImage(
    image: File, 
    transcription?: string
  ): Promise<{ analysis: string }> {
    const formData = new FormData();
    formData.append('image', image);
    
    if (transcription) {
      formData.append('transcription', transcription);
    }

    const response = await api.post('/analyze-image', formData, {
      headers: {
        'Content-Type': 'multipart/form-data',
      },
    });

    return response.data;
  },

  // Convert text to speech
  async textToSpeech(text: string): Promise<Blob> {
    const response = await api.post('/text-to-speech', 
      { text },
      { responseType: 'blob' }
    );

    return response.data;
  },

  // Health check
  async healthCheck(): Promise<{ message: string }> {
    const response = await api.get('/');
    return response.data;
  }
};

export interface PharmacyMedicine {
  name: string;
  strength: string;
  quantity: string;
}

export interface PharmacyScanResult {
  pharmacy_name: string | null;
  bill_date: string | null;
  doctor_name: string | null;
  symptom_or_diagnosis: string | null;
  notes: string | null;
  medicines: PharmacyMedicine[];
  raw_ocr_text: string;
  image_path: string | null;
  image_data_url: string | null;
  preview_url: string | null;
}

export interface PharmacyRecord {
  id: string;
  user_id: string;
  doctor_name: string | null;
  symptom_or_diagnosis: string;
  notes: string | null;
  pharmacy_name: string | null;
  bill_date: string | null;
  medicines: PharmacyMedicine[];
  image_path: string | null;
  image_data_url: string | null;
  preview_url: string | null;
  created_at: string;
}

async function getAuthHeaders(): Promise<Record<string, string>> {
  const { data } = await supabase.auth.getSession();
  const token = data?.session?.access_token;
  return token ? { Authorization: `Bearer ${token}` } : {};
}

export async function getTelegramLink(): Promise<string> {
  const { data } = await api.post('/api/telegram/link', {}, { headers: await getAuthHeaders() });
  return `https://t.me/MedlyHealthBot?start=link_${encodeURIComponent(data.token)}`;
}

export async function requestInsights(path: string, body?: object) {
  const response = await api.request({
    url: '/api/health-insights' + path,
    method: body ? 'POST' : 'GET',
    headers: await getAuthHeaders(),
    data: body,
  });
  return response.data;
}

export const pharmacyService = {
  async scanBill(image: File): Promise<PharmacyScanResult> {
    const headers = await getAuthHeaders();
    const formData = new FormData();
    formData.append('image', image);

    const response = await api.post('/api/pharmacy/scan', formData, {
      headers: {
        ...headers,
        'Content-Type': 'multipart/form-data',
      },
    });
    return response.data;
  },

  async listRecords(): Promise<PharmacyRecord[]> {
    const headers = await getAuthHeaders();
    const response = await api.get('/api/pharmacy/records', { headers });
    return response.data.records || [];
  },

  async saveRecord(payload: {
    doctor_name: string;
    symptom_or_diagnosis: string;
    notes: string;
    pharmacy_name: string;
    bill_date: string;
    medicines: PharmacyMedicine[];
    image_path: string | null;
    image_data_url: string | null;
  }): Promise<PharmacyRecord> {
    const headers = await getAuthHeaders();
    const response = await api.post('/api/pharmacy/records', payload, { headers });
    return response.data.record;
  },

  async deleteRecord(recordId: string): Promise<void> {
    const headers = await getAuthHeaders();
    await api.delete(`/api/pharmacy/records/${recordId}`, { headers });
  },

  async searchRecords(query: string): Promise<{
    matched: boolean;
    matches: PharmacyRecord[];
    answer: string;
  }> {
    const headers = await getAuthHeaders();
    const response = await api.post('/api/pharmacy/search', { query }, { headers });
    return response.data;
  },

  async deleteAllUserData(): Promise<{ deleted: boolean }> {
    const headers = await getAuthHeaders();
    const response = await api.delete('/api/user/data', { headers });
    return response.data;
  },
};

export default api;

export type UserProfileData = {
  id: string;
  email: string;
  first_name: string;
  last_name: string;
  timezone: string;
  telegram_connected: boolean;
  auto_checkin: boolean;
};

export const profileApi = {
  async get(): Promise<UserProfileData> {
    const headers = await getAuthHeaders();
    const { data } = await api.get<UserProfileData>('/api/profile', { headers });
    return data;
  },
  async update(payload: { first_name: string; last_name: string; email: string; timezone: string }): Promise<UserProfileData> {
    const headers = await getAuthHeaders();
    const { data } = await api.put<UserProfileData>('/api/profile', payload, { headers });
    return data;
  },
};

export type ReminderSummary = {
  connected: boolean;
  automatic?: boolean;
  upcoming: { id: string; title: string; consultation_id: string | null; when: string; rrule: string | null }[];
  recent: { response: string | null; due_at: string; reminders: { title: string; consultation_id: string | null } }[];
};

export const reminders = {
  async list(visit?: string): Promise<ReminderSummary> {
    return (await api.get('/api/reminders', { params: { visit }, headers: await getAuthHeaders() })).data;
  },
  async add(consultation_id: string, purpose: string, when: string, days: number) {
    await api.post('/api/reminders', { consultation_id, purpose, when, days,
      zone: Intl.DateTimeFormat().resolvedOptions().timeZone }, { headers: await getAuthHeaders() });
  },
  async checkins(enabled: boolean) {
    await api.put('/api/reminders/checkins', { enabled }, { headers: await getAuthHeaders() });
  },
  async cancel(id: string) {
    await api.delete('/api/reminders/' + id, { headers: await getAuthHeaders() });
  },
};
