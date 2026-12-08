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
  const productionApiUrl = process.env.REACT_APP_API_BASE_URL || 'https://ai-doctor-tq5i.onrender.com';
  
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
      formData.append('audio', audio, 'audio.wav');
    }
    
    // ✅ ADD TEXT INPUT TO FORMDATA
    if (textInput) {
      formData.append('text_input', textInput);
    }

    try {
      const response = await axios.post(
        `${API_BASE_URL}/medical-consultation`,
        formData,
        {
          headers: {
            'Content-Type': 'multipart/form-data',
          },
        }
      );

      return response.data;
    } catch (error) {
      console.error('Consultation API Error:', error);
      if (axios.isAxiosError(error)) {
        console.error('Response data:', error.response?.data);
        console.error('Response status:', error.response?.status);
        console.error('Response headers:', error.response?.headers);
      }
      throw error;
    }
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
