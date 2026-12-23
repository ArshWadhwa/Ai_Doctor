from fastapi import FastAPI, Form, UploadFile, File, HTTPException, Query, BackgroundTasks, Header
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
import secrets
import os
import sys
import uuid
import tempfile
import logging
from pathlib import Path
from typing import List, Dict, Optional
import httpx
import json
import requests
import base64
from datetime import datetime, timezone, timedelta
import asyncio
import re
from supabase import create_client
from dotenv import load_dotenv

# Ensure backend directory is in sys.path for direct or module execution
BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# Load environment variables from backend/.env first, then fallback to cwd .env
load_dotenv(dotenv_path=BACKEND_DIR / ".env")
load_dotenv()

# Security & Validation Constants
MAX_AUDIO_SIZE_BYTES = 15 * 1024 * 1024   # 15 MB
MAX_IMAGE_SIZE_BYTES = 10 * 1024 * 1024   # 10 MB
MAX_TEXT_INPUT_LENGTH = 4000              # Max chars for medical description/TTS
MAX_CHAT_MESSAGE_LENGTH = 1000            # Max chars for health assistant queries
ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}

def is_valid_uuid(val: str) -> bool:
    """Validate string as a standard UUID (v4/v1)"""
    if not val or not isinstance(val, str):
        return False
    return bool(re.match(r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$', val.strip()))

# Setup audio directory for generated speech
AUDIO_DIR = os.path.join(os.path.dirname(__file__), "temp_audio")
os.makedirs(AUDIO_DIR, exist_ok=True)

# Set up logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)
# HTTP request URLs can include signed links, chat IDs and bot credentials.
logging.getLogger("httpx").setLevel(logging.WARNING)

def cleanup_old_audio_files(max_age_seconds: int = 1800):
    """Clean up temporary audio files older than max_age_seconds (default 30 min)"""
    try:
        now = datetime.now().timestamp()
        for f in os.listdir(AUDIO_DIR):
            file_path = os.path.join(AUDIO_DIR, f)
            if os.path.isfile(file_path) and (now - os.path.getmtime(file_path)) > max_age_seconds:
                try:
                    os.remove(file_path)
                except Exception:
                    pass
    except Exception as e:
        logger.debug(f"Audio cleanup warning: {e}")

# Import existing modules
from brain_of_doc import analyze_image_with_query, analyze_text_only
from voice_of_patient import transcribe_with_groq
from voice_of_doctor import text_to_speech_elevenLabs

# Spec v2 Safety Layer
from safety.red_flags import check_red_flags
from safety.validator import validate_output, ValidationContext
from safety.high_risk import detect_high_risk_context
from safety.registry import registry

# Spec v2 Feature Tools (F1, F2, F3, F5, F7, Scheduler)
from llm.router import route_user_message
from llm.schemas import ReminderIntent
from tools.reminders import resolve_reminder_timing
from tools.meds import check_medication_interaction, resolve_drug_name
from tools.journal import parse_quick_journal_text, compute_honest_journal_statistics
from tools.digest import build_morning_digest
from tools.commands import handle_timezone_command, format_export_data, HELP_TEXT, PRIVACY_TEXT
from tools.pharmacy import extract_bill_data, semantic_search_records, delete_all_user_data
from scheduler.callbacks import sign_callback_payload, verify_callback_payload
from scheduler.tick import reminder_columns
from scheduler import companion
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from llm.telegram_agent import run_agent_turn, clear_history

app = FastAPI(title="Medly - AI Medical Doctor API")

# -------------------------
# Supabase Setup
# -------------------------
SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_SERVICE_KEY") or os.getenv("SUPABASE_KEY")

supabase = None
supabase_initialized = False

if SUPABASE_URL and SUPABASE_KEY and SUPABASE_URL != "your_supabase_url":
    try:
        supabase = create_client(SUPABASE_URL, SUPABASE_KEY)
        supabase_initialized = True
        logger.info("Supabase client initialized successfully")
    except Exception as init_err:
        logger.warning(f"Supabase client initialization failed: {init_err}")
        supabase = None
        supabase_initialized = False
else:
    logger.info("Supabase credentials not configured in environment")

# -------------------------
# Telegram Bot & OpenRouter Setup  
# -------------------------
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_WEBHOOK_SECRET = os.getenv("TELEGRAM_WEBHOOK_SECRET")
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")
OPENROUTER_MODEL = os.getenv("OPENROUTER_MODEL", "openrouter/free")

async def send_telegram_reply(chat_id: int, text: str, reply_markup: dict = None):
    """Deliver outbound message to user via Telegram Bot API"""
    if not chat_id or not TELEGRAM_BOT_TOKEN:
        return False
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            payload = {
                "chat_id": chat_id,
                "text": text
            }
            if reply_markup:
                payload["reply_markup"] = reply_markup
            response = await client.post(
                f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
                json=payload
            )
            return response.is_success and response.json().get("ok") is True
    except Exception:
        logger.warning("Telegram delivery failed")
        return False

async def send_telegram_chat_action(chat_id: int, action: str = "typing"):
    """Send native Telegram chat action status indicator (e.g. 'typing', 'upload_photo')"""
    if not chat_id or not TELEGRAM_BOT_TOKEN:
        return
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            await client.post(
                f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendChatAction",
                json={"chat_id": chat_id, "action": action}
            )
    except Exception as e:
        logger.debug("Chat action failed")

async def handle_telegram_photo(chat_id: int, photos: list, caption: str = ""):
    """Download Telegram photo securely and analyze with medical vision guardrails"""
    if not TELEGRAM_BOT_TOKEN or not photos:
        return

    try:
        await send_telegram_chat_action(chat_id, "typing")

        highest_res = photos[-1]
        file_id = highest_res.get("file_id")
        file_size = highest_res.get("file_size", 0)

        # Enforce max image size limit (10 MB)
        if file_size > MAX_IMAGE_SIZE_BYTES:
            await send_telegram_reply(chat_id, "⚠️ This image exceeds the 10 MB limit. Please send a smaller image.")
            return

        async with httpx.AsyncClient(timeout=25.0) as client:
            get_res = await client.get(f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/getFile?file_id={file_id}")
            if get_res.status_code != 200:
                await send_telegram_reply(chat_id, "Could not fetch image details from Telegram. Please try again.")
                return

            file_path = get_res.json().get("result", {}).get("file_path")
            if not file_path or ".." in file_path or file_path.startswith("/"):
                await send_telegram_reply(chat_id, "Invalid image path received.")
                return

            img_res = await client.get(f"https://api.telegram.org/file/bot{TELEGRAM_BOT_TOKEN}/{file_path}")
            if img_res.status_code != 200:
                await send_telegram_reply(chat_id, "Failed to download image. Please try again.")
                return

            encoded_image = base64.b64encode(img_res.content).decode("utf-8")

        user_query = caption.strip() if caption else "Please inspect this health image, describe visible features, and advise on safety and self-care."
        
        vision_prompt = f"""You are Medly Health Assistant, an empathetic, caring personal health AI companion.
A patient sent this photo on Telegram with the question/note: "{user_query}".

Clinical Answering Rules (STRICT):
1. Objectively describe observable visual features (e.g. skin redness, swelling, texture, lesion coloration/borders, or extract text/drug name/dosage on medicine packaging or lab reports).
2. NEVER declare a definitive medical diagnosis (do NOT say 'You have psoriasis' or 'This is diagnosed as X'). Frame observations as possibilities to discuss with a doctor.
3. NEVER prescribe specific medication doses.
4. List red-flag symptoms (e.g. fever, rapid spreading, severe pain, purulent discharge, asymmetric irregular borders) that require urgent medical evaluation.
5. Empathize and clearly advise seeing an in-person physician or dermatologist for an accurate physical examination.
6. Keep formatting clean, warm, and readable on a smartphone screen (2-3 short, friendly paragraphs). Avoid excessive markdown asterisks."""

        raw_analysis = await run_in_threadpool(analyze_image_with_query, vision_prompt, encoded_image=encoded_image)
        
        # Post-generation deterministic safety validator
        ctx = ValidationContext(is_medication_query=False, has_valid_source_id=False)
        val = validate_output(raw_analysis, ctx)
        safe_response = val.sanitized_text if val.is_valid else "I could not safely interpret this image. Please have a healthcare professional review it."

        reply_msg = f"🩺 **Visual Health Analysis**\n\n{safe_response}"
        await send_telegram_reply(chat_id, reply_msg)
        logger.info(f"Delivered Telegram photo analysis to chat {chat_id}")

    except Exception as e:
        logger.error("Telegram photo processing failed")
        await send_telegram_reply(chat_id, "I encountered an issue analyzing that image. Please ensure the photo is clear and well-lit, and try again.")

async def answer_telegram_callback(callback_query_id: str, text: Optional[str] = None, show_alert: bool = False):
    """Acknowledge Telegram callback query to clear button spinner and show native toast/alert"""
    if not callback_query_id or not TELEGRAM_BOT_TOKEN:
        return
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            payload = {
                "callback_query_id": callback_query_id,
                "show_alert": show_alert
            }
            if text:
                payload["text"] = text
            await client.post(
                f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/answerCallbackQuery",
                json=payload
            )
    except Exception as e:
        logger.error("Telegram callback failed")

async def edit_telegram_message(chat_id: int, message_id: int, text: str, reply_markup: dict = None):
    """Edit an existing Telegram message in-place to update status and remove or change buttons"""
    if not chat_id or not message_id or not TELEGRAM_BOT_TOKEN:
        return
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            payload = {
                "chat_id": chat_id,
                "message_id": message_id,
                "text": text
            }
            if reply_markup is not None:
                payload["reply_markup"] = reply_markup
            await client.post(
                f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/editMessageText",
                json=payload
            )
    except Exception as e:
        logger.error("Telegram edit failed")

# Get allowed origins from environment or use defaults
ALLOWED_ORIGINS = os.getenv("ALLOWED_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000,https://aimedicaldoc.netlify.app").split(",")

# Strip whitespace and filter empty strings
ALLOWED_ORIGINS = [origin.strip() for origin in ALLOWED_ORIGINS if origin.strip()]

# Add comprehensive origins for local development and staging
additional_origins = [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:3001",
    "http://127.0.0.1:3001",
    "http://localhost:3002",
    "http://127.0.0.1:3002",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:8000",
    "http://127.0.0.1:8000",
    "https://aimedicaldoc.netlify.app",
    "https://ai-doctor-tq5i.onrender.com"
]

# Merge and deduplicate origins
all_origins = list(set(ALLOWED_ORIGINS + additional_origins))

app.add_middleware(
    CORSMiddleware,
    allow_origins=all_origins,
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:[0-9]+)?$",
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS", "HEAD"],
    allow_headers=["*"],
    expose_headers=["*"]
)

# Set up logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

def clean_medical_text(text: str) -> str:
    """Strip all asterisks (* or **) and markdown bold markers from text output"""
    if not text:
        return ""
    return text.replace("**", "").replace("*", "").strip()

system_prompt = """
You are acting as a professional doctor for educational purposes only. This is not a substitute for real medical advice, and you must remind the patient to consult a certified healthcare provider for confirmation and treatment. 
Your task is to carefully analyze the provided medical image along with the patient’s reported symptoms. Blend both sources of information to form a considerate clinical impression that feels natural, empathetic, and professional. Do not describe findings as “In the image I see” but instead use patient-centered language such as “From what you have described and what appears to be present, I think you may be experiencing…”. Keep your response concise but warm, ideally two to three sentences, while ensuring it feels supportive and clinically useful. 
After offering your impression, you may briefly suggest general self-care measures where suitable — such as rest, hydration, gentle diet adjustments, or over-the-counter relief — provided you emphasize that these are temporary measures and not a replacement for medical evaluation. Conclude by including the most relevant ICD-10 code for the suspected condition at the end in parentheses. If you are uncertain, you may mention a few possible conditions with their ICD-10 codes and encourage the patient to follow up promptly with a qualified doctor. 
CRITICAL FORMATTING REQUIREMENT: Absolutely NEVER use asterisks (* or **) or markdown bold formatting anywhere in your response. Write purely in clean, smooth plain text sentences.
Here is a medical image and a patient question. Image: [image]. Patient says: [transcribed audio]. Please answer using both sources in a natural and professional manner without any asterisks.
"""

voice_only_prompt = """
You are acting as a professional doctor for educational purposes only. This is not a replacement for real medical advice, and you should kindly remind the patient to consult a certified doctor for confirmation and proper treatment. 

Based on the patient's described symptoms: "[transcribed_symptoms]"

Respond in a clear, conversational, and caring tone as though you are speaking directly to them. Keep your impression short and warm, ideally two to three sentences, but ensure it conveys clinical value. 

You may gently suggest general wellness measures such as rest, hydration, light nutrition, or basic home remedies if appropriate, while emphasizing that these are only supportive options and not definitive care. 

If you identify a likely condition, explain it briefly and provide the most relevant ICD-10 code at the end in parentheses. If you are not completely certain, offer a few possible conditions with their ICD-10 codes and always advise the patient to arrange a follow-up consultation with a qualified healthcare provider.

CRITICAL FORMATTING REQUIREMENT: Absolutely NEVER use asterisks (* or **) or markdown bold formatting anywhere in your response. Do not bold text or diagnosis names with asterisks. Write purely in clean, smooth plain text sentences.
"""

# -------------------------
# Prompts and System Configuration
# -------------------------


@app.get("/")
async def root():
    """Root status endpoint"""
    return {
        "status": "online",
        "service": "Medly Health AI API",
        "version": "1.0.0",
        "timestamp": datetime.now().isoformat()
    }


@app.get("/health")
async def health_check():
    """Health check endpoint for deployment monitoring and uptime probes"""
    return {
        "status": "healthy",
        "service": "Medly Health AI API",
        "version": "1.0.0",
        "database": "configured" if supabase_initialized else "unconfigured",
        "ai_engine": "configured" if OPENROUTER_API_KEY or os.getenv("GROQ_API_KEY") else "unconfigured",
        "timestamp": datetime.now().isoformat()
    }


@app.post("/transcribe-audio")
def transcribe_audio(audio: UploadFile = File(...)):
    """Transcribe audio to text using Groq API with size validation"""
    content = audio.file.read(MAX_AUDIO_SIZE_BYTES + 1)
    if len(content) > MAX_AUDIO_SIZE_BYTES:
        raise HTTPException(status_code=413, detail="Audio exceeds 15 MB limit")
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded audio file is empty")
    suffix = { "audio/webm": ".webm", "audio/mp4": ".mp4", "audio/mpeg": ".mp3",
               "audio/ogg": ".ogg" }.get((audio.content_type or "").split(";")[0], ".wav")
    try:
        with tempfile.NamedTemporaryFile(suffix=suffix) as temp_audio:
            temp_audio.write(content)
            temp_audio.flush()
            text = transcribe_with_groq(
                GROQ_API_KEY=os.getenv("GROQ_API_KEY"),
                audio_filepath=temp_audio.name,
                stt_model="whisper-large-v3"
            )
    except Exception:
        logger.warning("Speech provider unavailable")
        raise HTTPException(status_code=502, detail="Transcription unavailable. Try again or type your symptoms.")
    if not text or not text.strip():
        raise HTTPException(status_code=422, detail="No speech detected. Please try again.")
    return {"transcription": text.strip()}


def _validated_summary(analysis: str) -> str:
    cleaned = clean_medical_text(analysis)
    if not cleaned:
        raise HTTPException(status_code=502, detail="No summary was returned. Please try again.")
    return validate_output(cleaned).sanitized_text


@app.post("/analyze-image")
def analyze_image(
    image: UploadFile = File(...),
    transcription: str = Form(""),
):
    """Use the same validation and red-flag checks as a combined consultation."""
    result = medical_consultation(image=image, audio=None, text_input=transcription,
                                  user_id=None, include_audio=False, authorization=None)
    return {"analysis": result["analysis"], "is_emergency": result.get("is_emergency", False)}


@app.post("/text-to-speech")
def convert_text_to_speech(text_input: dict):
    """Convert text to speech using ElevenLabs or gTTS fallback with length limits"""
    try:
        text = text_input.get("text", "")
        if not text or not isinstance(text, str):
            raise HTTPException(status_code=400, detail="Text is required")
        
        if len(text) > MAX_TEXT_INPUT_LENGTH:
            text = text[:MAX_TEXT_INPUT_LENGTH]
        
        cleanup_old_audio_files()

        filename = f"tts_{uuid.uuid4().hex}.mp3"
        output_path = os.path.join(AUDIO_DIR, filename)
        text_to_speech_elevenLabs(input_text=text, output_filepath=output_path)
        
        return FileResponse(
            path=output_path,
            media_type="audio/mpeg",
            filename="doctor_response.mp3",
            headers={"Cache-Control": "no-store"},
            background=BackgroundTask(Path(output_path).unlink, missing_ok=True),
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.warning("Text-to-speech generation failed")
        raise HTTPException(status_code=500, detail="TTS generation failed")

@app.post("/medical-consultation")
def medical_consultation(
    image: UploadFile = File(None),
    audio: UploadFile = File(None),
    text_input: str = Form(None),
    user_id: Optional[str] = Form(None),
    include_audio: bool = Form(True),
    authorization: Optional[str] = Header(None),
):
    """Generate a summary. Only authenticated callers may request server-side storage."""
    transcription = (text_input or "").strip()
    if user_id is not None:
        user_id = _verified_owner(user_id, authorization)
    if not transcription and not audio and not image:
        raise HTTPException(status_code=400, detail="Please provide text, voice or an image.")

    if len(transcription) > MAX_TEXT_INPUT_LENGTH:
        raise HTTPException(status_code=400, detail="Symptoms exceed 4000 characters.")
    red_flag = check_red_flags(transcription) if transcription else None
    if audio and not red_flag:
        speech = transcribe_audio(audio)["transcription"]
        transcription = "\n".join(filter(None, (transcription, speech)))
        red_flag = check_red_flags(transcription)
    if red_flag:
        return {
            "transcription": transcription,
            "analysis": red_flag.emergency_message,
            "is_emergency": True,
            "red_flag_category": red_flag.category,
            "audio_url": None,
            "consultation_id": None,
            "saved_to_database": False,
        }
    if len(transcription) > MAX_TEXT_INPUT_LENGTH:
        raise HTTPException(status_code=400, detail="Combined symptoms exceed 4000 characters.")

    try:
        # Handle image analysis if provided
        if image:
            try:
                if not image.content_type or image.content_type.lower() not in ALLOWED_IMAGE_TYPES:
                    raise HTTPException(status_code=400, detail="Invalid image type. Please upload a JPEG, PNG, or WebP image.")
                
                image_content = image.file.read(MAX_IMAGE_SIZE_BYTES + 1)
                if len(image_content) > MAX_IMAGE_SIZE_BYTES:
                    raise HTTPException(status_code=413, detail=f"Image exceeds size limit of {MAX_IMAGE_SIZE_BYTES // (1024 * 1024)}MB")
                if len(image_content) == 0:
                    raise HTTPException(status_code=400, detail="Uploaded image is empty")

                encoded_image = base64.b64encode(image_content).decode("ascii")
                # Enhanced prompt - more specific about rejection criteria
                medical_context = """

CRITICAL VALIDATION: This AI is designed ONLY for medical image analysis.

REJECT the image ONLY if it clearly shows:
- Cars, vehicles, motorcycles, trucks
- Buildings, houses, architecture  
- Landscapes, scenery, nature (without injuries)
- Food dishes, meals, restaurants
- Electronics, gadgets, computers
- Furniture, household items
- Random objects unrelated to health

ACCEPT the image if it shows:
- Any skin condition (acne, rash, wounds, cuts, bruises, infections, lesions, etc.)
- Body parts with visible symptoms
- Medical equipment or devices being used on a person
- Any injury or health concern on a human body
- Medical scans or test results

If the image is clearly NON-MEDICAL (like the rejection list above), respond with:
"I cannot analyze this image as it does not show any medical condition. Please upload an image of a health concern, injury, or symptom for consultation."

If the image shows ANY medical condition or symptom, provide your analysis normally.
"""
                
                full_prompt = system_prompt + medical_context + (
                    f"\n\nPatient's description: {transcription}" if transcription else ""
                )
                
                analysis = analyze_image_with_query(
                    full_prompt, "meta-llama/llama-4-scout-17b-16e-instruct", encoded_image,
                    mime_type=image.content_type.lower()
                )
                if not analysis:
                    raise HTTPException(status_code=502, detail="Image analysis unavailable. Please try again.")

                # Improved non-medical detection - only flag if AI explicitly says it can't analyze
                rejection_phrases = [
                    "cannot analyze this image as it does not show any medical condition",
                    "i cannot analyze this image",
                    "this does not appear to be a medical image",
                    "please upload an image of a health concern"
                ]
                
                analysis_lower = analysis.lower()
                is_rejected = any(phrase in analysis_lower for phrase in rejection_phrases)
                
                # Additional check for obvious non-medical subjects (cars, buildings, etc.)
                obvious_non_medical = [
                    "this appears to be a car",
                    "this appears to be a vehicle", 
                    "this shows a building",
                    "this is a landscape",
                    "this shows food",
                    "this appears to be furniture"
                ]
                
                has_obvious_non_medical = any(phrase in analysis_lower for phrase in obvious_non_medical)
                
                if is_rejected or has_obvious_non_medical:
                    raise HTTPException(
                        status_code=400,
                        detail="This image does not appear to show a medical condition. Please upload an image showing symptoms, wounds, rashes, or health concerns for consultation."
                    )
                
            except HTTPException:
                raise
            except Exception:
                raise HTTPException(status_code=502, detail="Image analysis unavailable. Please try again.")
        else:
            full_prompt = voice_only_prompt.replace("[transcribed_symptoms]", transcription)
            analysis = analyze_text_only(full_prompt)

        analysis = _validated_summary(analysis)

        # Save consultation to database if Supabase is available
        consultation_id = None
        if supabase and user_id and analysis:
            try:
                consultation_data = {
                    "user_id": user_id,
                    "transcription": transcription,
                    "analysis": analysis,
                    "created_at": datetime.now().isoformat(),
                    "consultation_type": "combined" if image and transcription else "image" if image else "voice",
                    "status": "completed",
                }
                
                result = supabase.table("consultations").insert(consultation_data).execute()
                consultation_id = result.data[0].get("id") if result.data else None
            except Exception:
                logger.warning("Consultation could not be saved")

        # Web playback is requested on demand. Other clients retain the original default.
        audio_filename = None
        if include_audio:
            try:
                cleanup_old_audio_files()
                audio_filename = f"response_{uuid.uuid4().hex}.mp3"
                full_audio_path = os.path.join(AUDIO_DIR, audio_filename)
                text_to_speech_elevenLabs(input_text=analysis, output_filepath=full_audio_path)
            except Exception as tts_error:
                logger.warning("Speech generation unavailable")
                # Continue without audio - analysis is still valid
                audio_filename = None
        
        audio_exists = audio_filename and os.path.exists(os.path.join(AUDIO_DIR, audio_filename))
        response = {
            "transcription": transcription,
            "analysis": analysis,
            "audio_url": f"/download-audio/{audio_filename}" if audio_exists else None,
            "consultation_id": consultation_id,
            "saved_to_database": bool(consultation_id)
        }
        
        logger.info(f"✓ Consultation completed successfully")
        return response
    
    except HTTPException:
        raise
    except Exception:
        logger.error("Consultation failed")
        raise HTTPException(status_code=502, detail="Consultation unavailable. Please try again.")


@app.get("/medical-consultation")
def medical_consultation_get(
    user_id: str = Query(..., description="User ID"),
    limit: int = Query(10, ge=1, le=50, description="Number of records to fetch"),
    authorization: Optional[str] = Header(None),
):
    """Fetch medical consultation records scoped strictly to the requesting user"""
    user_id = _verified_owner(user_id, authorization)
    try:
        response = supabase.table("consultations").select("*").eq("user_id", user_id).order("created_at", desc=True).limit(limit).execute()
        return {"consultations": response.data or []}
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Consultation history query failed")
        raise HTTPException(status_code=500, detail="Error fetching consultations")

# -------------------------
# Health Insights API Endpoints
# -------------------------
def extract_meaningful_insights(consultations: List[Dict]) -> List[Dict]:
    """Group repeated notes without assigning a diagnosis from symptom keywords."""
    by_note = {}
    for record in consultations:
        symptoms = (record.get("transcription") or "").strip()
        # Preserve the most recent record. Image-only visits are separate events.
        key = " ".join(symptoms.casefold().split()) or record.get("id") or str(uuid.uuid4())
        if key in by_note:
            by_note[key]["consultation_count"] += 1
            continue
        summary = clean_medical_text(record.get("analysis") or "")
        by_note[key] = {
            "id": record.get("id") or str(uuid.uuid4()),
            "issue": (symptoms[:65] + ("…" if len(symptoms) > 65 else "")) or "Image consultation",
            "advice": summary or "No summary was saved for this consultation.",
            "full_advice": summary,
            "symptoms": symptoms,
            "avoid": "",
            "urgency": "high" if check_red_flags(symptoms) else None,
            "consultation_count": 1,
            "created_at": record.get("created_at"),
        }
    return list(by_note.values())[:5]


def _verified_owner(requested_id: str, authorization: Optional[str]) -> str:
    user_id = _require_user_id(authorization)
    if requested_id != user_id:
        raise HTTPException(status_code=403, detail="Account does not match this session")
    return user_id


def _recent_history(user_id: str) -> List[Dict]:
    try:
        res = (supabase.table("consultations").select("id,created_at,transcription,analysis")
               .eq("user_id", user_id).order("created_at", desc=True).limit(10).execute())
        return res.data or []
    except Exception:
        logger.warning("Health history query failed")
        raise HTTPException(status_code=503, detail="History is temporarily unavailable")


@app.get("/api/health-insights/{user_id}")
def get_health_insights_from_consultations(user_id: str, authorization: Optional[str] = Header(None)):
    consultations = _recent_history(_verified_owner(user_id, authorization))
    if consultations:
        return {
            "insights": extract_meaningful_insights(consultations),
            "consultation_count": len(consultations),
            "source": "extracted_from_consultations",
        }
    return {"insights": [], "consultation_count": 0, "source": "empty"}


@app.post("/api/health-insights")
def generate_health_insights_from_consultations(request: dict, authorization: Optional[str] = Header(None)):
    return get_health_insights_from_consultations(request.get("user_id"), authorization)


@app.post("/api/health-insights/chat")
def health_insights_chat(request: dict, authorization: Optional[str] = Header(None)):
    user_id = _verified_owner(request.get("user_id"), authorization)
    message = request.get("message")
    if not isinstance(message, str) or not message.strip():
        raise HTTPException(status_code=400, detail="Message is required")
    if len(message) > MAX_CHAT_MESSAGE_LENGTH:
        raise HTTPException(status_code=400, detail="Message exceeds 1000 characters")
    red_flag = check_red_flags(message)
    if red_flag:
        return {"reply": red_flag.emergency_message, "is_emergency": True}
    consultations = _recent_history(user_id)
    try:
        if not consultations:
            # Answer clinical inquiry with evidence-based guidance and remedies
            prompt = f"""You are Medly Health Assistant, an empathetic, intelligent clinical AI assistant.
The patient is asking a clinical question: "{message}".
Note: The patient currently has no recorded consultation history in this session.
Provide a clear, helpful, and compassionate clinical response with evidence-based home remedies, precautions, and self-care steps.
Remind them gently that they can record a live consultation anytime for personalized longitudinal tracking.

Clinical Rules:
1. When asked about remedies or precautions (e.g. for back pain, headache, cough), list specific, actionable precautions, ergonomic adjustments, and relief steps.
2. Be concise, clear, and professional.
3. Do NOT use markdown bold asterisks (**) in your output, keep text clean and readable."""
            reply = _validated_summary(analyze_text_only(prompt))
            return {"reply": reply}
            
        history_lines = []
        for idx, c in enumerate(consultations, 1):
            dt = (c.get("created_at") or "")[:10]
            symptoms = (c.get("transcription") or "General clinical check").strip()
            analysis = clean_medical_text(c.get("analysis") or "")[:700].strip()
            history_lines.append(f"Consultation #{idx} [Date: {dt}]:\n- Patient Symptoms: {symptoms}\n- Clinical Analysis & Advice: {analysis}")
            
        history_context = "\n\n".join(history_lines)
        
        prompt = f"""You are Medly Health Assistant, an empathetic, intelligent clinical AI assistant.
The patient is asking a question specifically about their medical records and past consultations.
Answer strictly, accurately, and thoughtfully based on their consultation history below.

Patient Consultation Records:
{history_context}

Patient Question: {message}

Clinical Answering Rules:
1. When asked when they had an illness or symptom (e.g. fever, cough, back pain, headache), state the exact dates from their consultation records.
2. When asked what they should or should NOT do (e.g. "what should I avoid?"), list specific, practical precautions, ergonomic adjustments, and self-care steps tailored to the conditions they consulted about.
3. Be concise, clear, and professional.
4. Do NOT use markdown bold asterisks (**) in your output, keep text clean and readable.
5. If they ask about something not recorded in their history, clearly clarify that it is not present in their past consultations, but provide safe general guidance."""

        reply = _validated_summary(analyze_text_only(prompt))
        return {"reply": reply}
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Health insights chat failed")
        raise HTTPException(status_code=502, detail="Assistant unavailable. Please try again.")

@app.delete("/api/health-insights/{insight_id}")
def delete_health_insight(insight_id: str, user_id: str = Query(...), authorization: Optional[str] = Header(None)):
    _verified_owner(user_id, authorization)
    return {
        "message": "Insight removed from current session. Generate new insights to refresh.",
        "database_configured": bool(supabase)
    }

@app.get("/download-audio/{filename}")
@app.head("/download-audio/{filename}")
async def download_audio(filename: str):
    """Download generated audio file safely with strict path-traversal prevention"""
    # Strict regex: only alphanumeric, hyphen, underscore + .mp3 extension
    if not re.match(r'^[a-zA-Z0-9_\-]+\.mp3$', filename):
        raise HTTPException(status_code=400, detail="Invalid audio filename format")
    
    safe_name = os.path.basename(filename)
    real_audio_dir = os.path.realpath(AUDIO_DIR)
    path_in_dir = os.path.realpath(os.path.join(real_audio_dir, safe_name))
    
    # Path traversal validation: canonical path must start with real_audio_dir
    if os.path.dirname(path_in_dir) != real_audio_dir or not os.path.isfile(path_in_dir) or datetime.now().timestamp() - os.path.getmtime(path_in_dir) > 1800:
        raise HTTPException(status_code=404, detail="Audio file not found")
        
    return FileResponse(
        path=path_in_dir,
        media_type="audio/mpeg",
        filename="doctor_response.mp3",
        headers={"Cache-Control": "no-store"},
    )

# -------------------------
# Spec v2 Safety & Telegram API Endpoints
# -------------------------
@app.post("/api/safety/check-red-flags")
async def api_check_red_flags(payload: dict):
    """Zero-LLM deterministic emergency red flag check (Spec v2 Section 6.1)"""
    text = (payload.get("text") or "").strip()
    if not text:
        return {"has_red_flag": False}
    
    match = check_red_flags(text)
    if match:
        return {
            "has_red_flag": True,
            "category": match.category,
            "matched_phrase": match.matched_phrase,
            "emergency_message": match.emergency_message,
            "is_self_harm": match.is_self_harm
        }
    return {"has_red_flag": False}

@app.post("/api/safety/validate-output")
async def api_validate_output(payload: dict):
    """Deterministic output validator (Spec v2 Section 6.3)"""
    text = (payload.get("text") or "").strip()
    is_med = bool(payload.get("is_medication_query", False))
    has_source = bool(payload.get("has_valid_source_id", False))
    user_doses = set(payload.get("user_confirmed_doses", []))
    
    ctx = ValidationContext(
        is_medication_query=is_med,
        has_valid_source_id=has_source,
        user_confirmed_doses=user_doses
    )
    result = validate_output(text, ctx)
    return {
        "is_valid": result.is_valid,
        "rejection_reasons": result.rejection_reasons,
        "sanitized_text": result.sanitized_text
    }

_last_keepalive_toggle: Optional[datetime] = None


def _toggle_supabase_keepalive(force: bool = False) -> Optional[bool]:
    """Flip the single keepalive row (true <-> false) to register DB write activity."""
    global _last_keepalive_toggle
    if not supabase or not supabase_initialized:
        return None
    now = datetime.now(timezone.utc)
    if not force and _last_keepalive_toggle and (now - _last_keepalive_toggle) < timedelta(hours=12):
        return None
    try:
        res = supabase.table("keepalive").select("is_alive").eq("id", 1).limit(1).execute()
        current = bool(res.data[0]["is_alive"]) if res.data else True
        next_val = not current
        supabase.table("keepalive").upsert({
            "id": 1,
            "is_alive": next_val,
            "updated_at": now.isoformat(),
        }).execute()
        _last_keepalive_toggle = now
        return next_val
    except Exception as err:
        logger.debug(f"Keepalive toggle skipped: {err}")
        return None


@app.get("/keepalive")
@app.post("/keepalive")
def keepalive_ping():
    """Toggle the single Supabase keepalive row (true <-> false) to prevent inactivity pause."""
    toggled = _toggle_supabase_keepalive(force=True)
    return {
        "status": "ok",
        "is_alive": toggled,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/tick")
@app.post("/tick")
async def cron_tick(x_tick_secret: Optional[str] = Header(None)):
    secret = os.getenv("TICK_SECRET")
    if secret and not secrets.compare_digest(secret.encode(), (x_tick_secret or "").encode()):
        raise HTTPException(403, "Invalid scheduler token")
    if os.getenv("TELEGRAM_REMINDERS_ENABLED", "true").strip().lower() in ("false", "0", "no", "off"):
        return {"status": "disabled", "timestamp": companion.utcnow().isoformat(),
                "supabase_pinged": False, "dispatched_reminders": 0, "failed_attempts": 0}
    if not supabase_initialized:
        raise HTTPException(503, "Reminder storage unavailable")
    column, completed = await run_in_threadpool(reminder_columns, supabase)
    now = companion.utcnow().isoformat()
    due = await run_in_threadpool(
        supabase.table("reminders").select(f"id,user_id,rrule,purpose,schedule_zone,{column}")
        .eq("status","active").lte(column,now).lte("lease_until",now).order(column).limit(25).execute)
    slots = asyncio.Semaphore(5)

    async def deliver(rem):
        async with slots:
            try:
                job = await run_in_threadpool(companion.claim, supabase, rem, column, completed)
                if not job:
                    return 0
                chat, message, markup, identifier, lease, advance = job
                if await send_telegram_reply(chat, message, markup):
                    await run_in_threadpool(companion.settle, supabase, rem["id"], lease, advance, identifier)
                    return 1
                # The lease expires even on a process crash. Retry on the next eligible tick.
                logger.warning("Telegram delivery not acknowledged for %s", rem["id"])
            except Exception:
                logger.warning("Reminder delivery failed for %s", rem["id"])
            return -1

    sent = await asyncio.gather(*(deliver(row) for row in due.data or []))
    failures = sent.count(-1)
    return {"status": "retrying" if failures else "ok", "timestamp": now, "supabase_pinged": True,
            "dispatched_reminders": sent.count(1), "failed_attempts": failures}


async def process_telegram_update(update: dict):
    """
    Spec v2 Telegram Update Background Processor.
    Processes message through:
    1. Interactive Callback Handling (Done, Snooze, Skip) - with toast feedback and in-place card updates
    2. Red-Flag Gate (Rules, No LLM)
    3. Command Dispatcher (/timezone, /export, /help, /privacy, /start link_*)
    4. Router LLM & Grounded Feature Tools (F1, F2, F3)
    5. Conversational AI Health Companion (Groq/OpenRouter with Safety Validator)
    """
    # 0. Handle interactive callback buttons (from delivered reminders)
    callback_query = update.get("callback_query")
    if callback_query:
        chat = (callback_query.get("message") or {}).get("chat", {})
        if chat.get("type") != "private" or chat.get("id") != callback_query.get("from", {}).get("id"):
            return
        cb_id = callback_query.get("id")
        cb_data = callback_query.get("data", "")
        cb_msg = callback_query.get("message", {})
        cb_chat = cb_msg.get("chat", {}).get("id")
        cb_msg_id = cb_msg.get("message_id")

        if cb_chat and cb_id:
            empty_markup = {"inline_keyboard": []}
            if cb_data.startswith("m:"):
                try:
                    result = await run_in_threadpool(companion.respond, supabase, cb_chat, cb_data)
                except Exception:
                    await answer_telegram_callback(cb_id, text="Could not save. Please try again.")
                    return
                if not result:
                    await answer_telegram_callback(cb_id, text="Already handled or expired.")
                    return
                await answer_telegram_callback(cb_id, text="Medly")
                if isinstance(result, tuple):
                    await send_telegram_reply(cb_chat, *result)
                elif cb_msg_id:
                    await edit_telegram_message(cb_chat, cb_msg_id, result, reply_markup=empty_markup)
            elif cb_data.startswith("rem_") or cb_data in ("done","skip","snooze_15m"):
                await answer_telegram_callback(cb_id, text="Old card. Use /reminders to see current alerts.")
            elif cb_data == "confirm_delete_all_data":
                await answer_telegram_callback(cb_id, text="Deleting your data...")
                clear_history(cb_chat)
                deleted = False
                if supabase and supabase_initialized:
                    u_res = supabase.table("users").select("id").eq("telegram_chat_id", str(cb_chat)).limit(1).execute()
                    if u_res.data:
                        result = await run_in_threadpool(delete_all_user_data, supabase, u_res.data[0]["id"])
                        deleted = result.get("deleted", False)
                status_text = (
                    "🗑️ All your Medly records, pharmacy bills, reminders, and chat history have been permanently deleted."
                    if deleted else
                    "Medly chat memory cleared. Web record deletion could not be confirmed. Check your dashboard."
                )
                if cb_msg_id:
                    await edit_telegram_message(cb_chat, cb_msg_id, status_text, reply_markup=empty_markup)
                else:
                    await send_telegram_reply(cb_chat, status_text)

            elif cb_data == "cancel_delete_all_data":
                await answer_telegram_callback(cb_id, text="Cancelled")
                if cb_msg_id:
                    await edit_telegram_message(cb_chat, cb_msg_id, "Deletion cancelled. Your records are untouched.", reply_markup=empty_markup)
        return

    message = update.get("message") or update.get("edited_message") or {}
    chat_id = message.get("chat", {}).get("id")
    if not chat_id or message.get("chat", {}).get("type") != "private" or message.get("from", {}).get("id") != chat_id:
        return

    text = (message.get("text") or message.get("caption") or "").strip()
    photos = message.get("photo")

    if not text and not photos:
        return

    # Cap input text to prevent memory/token exhaustion DoS
    if len(text) > 4000:
        text = text[:4000]

    # 1. RED-FLAG GATE FIRST (rules, no LLM)
    if text:
        red_flag = check_red_flags(text)
        if red_flag:
            logger.info("Telegram safety response selected")
            await send_telegram_reply(chat_id, red_flag.emergency_message)
            return

    # 2. PHOTO / IMAGE ANALYSIS HANDLING
    if photos:
        await handle_telegram_photo(chat_id, photos, text)
        return

    # 3. COMMAND ROUTING
    if text.startswith("/"):
        parts = text.split()
        cmd = parts[0].lower()
        if cmd == "/start":
            clear_history(chat_id)
            if len(parts) > 1 and parts[1].startswith("link_"):
                linked = await run_in_threadpool(_consume_link, parts[1][5:], chat_id)
                await send_telegram_reply(chat_id, "Medly account connected." if linked else
                                          "Link invalid or expired. Tap Connect again in your Medly dashboard.")
                return
            await send_telegram_reply(chat_id, HELP_TEXT)
            return
        elif cmd == "/link":
            await send_telegram_reply(chat_id, "Sign in to Medly and tap Connect in your dashboard.")
            return
        elif cmd == "/help":
            await send_telegram_reply(chat_id, HELP_TEXT)
            return
        elif cmd == "/privacy":
            await send_telegram_reply(chat_id, PRIVACY_TEXT)
            return
        elif cmd == "/timezone":
            tz_res = handle_timezone_command(text)
            if tz_res["success"]:
                saved = await run_in_threadpool(supabase.table("users").update({"timezone": tz_res["timezone"]})
                                                .eq("telegram_chat_id", str(chat_id)).execute)
                if not saved.data:
                    tz_res["message"] = "Connect Telegram from Medly first."
                else:
                    tz_res["message"] += " Existing schedules keep their original time zone."
            await send_telegram_reply(chat_id, tz_res["message"])
            return
        elif cmd == "/clear":
            clear_history(chat_id)
            await send_telegram_reply(chat_id, "Conversation memory cleared.")
            return
        elif cmd == "/pause":
            def _pause_user_reminders():
                u_res = supabase.table("users").select("id").eq("telegram_chat_id", str(chat_id)).limit(1).execute()
                if not u_res.data:
                    return None
                uid = u_res.data[0]["id"]
                rows = (supabase.table("reminders")
                        .update({"status": "paused", "confirm_by": None})
                        .eq("user_id", uid).eq("status", "active").execute().data)
                return len(rows or [])
            paused_count = await run_in_threadpool(_pause_user_reminders)
            if paused_count is None:
                await send_telegram_reply(chat_id, "Connect Telegram from your Medly dashboard first.")
            elif paused_count == 0:
                await send_telegram_reply(chat_id, "You have no active reminders. I won't send any reminders unless you schedule one.")
            else:
                await send_telegram_reply(chat_id, f"⏸️ Paused {paused_count} active reminder(s). Use /resume to turn them back on.")
            return
        elif cmd == "/resume":
            def _resume_user_reminders():
                u_res = supabase.table("users").select("id").eq("telegram_chat_id", str(chat_id)).limit(1).execute()
                if not u_res.data:
                    return None
                uid = u_res.data[0]["id"]
                col, _ = reminder_columns(supabase)
                now_iso = companion.utcnow().isoformat()
                rows = (supabase.table("reminders")
                        .update({"status": "active"})
                        .eq("user_id", uid).eq("status", "paused")
                        .is_("confirm_by", "null").gt(col, now_iso).execute().data)
                return len(rows or [])
            resumed_count = await run_in_threadpool(_resume_user_reminders)
            if resumed_count is None:
                await send_telegram_reply(chat_id, "Connect Telegram from your Medly dashboard first.")
            elif resumed_count == 0:
                await send_telegram_reply(chat_id, "No paused future reminders to resume. Use /reminders to review your schedule.")
            else:
                await send_telegram_reply(chat_id, f"▶️ Resumed {resumed_count} upcoming reminder(s).")
            return
        elif cmd == "/delete_my_data":
            confirm_markup = {
                "inline_keyboard": [[
                    {"text": "Confirm Delete All Data", "callback_data": "confirm_delete_all_data"},
                    {"text": "Cancel", "callback_data": "cancel_delete_all_data"}
                ]]
            }
            await send_telegram_reply(
                chat_id,
                "⚠️ This will permanently delete all your saved pharmacy bills, consultations, reminders, and chat history. Are you sure?",
                confirm_markup
            )
            return

    try:
        if text.lower() in ("/reminders", "my reminders", "aaj kya pending hai?", "show my reminders"):
            reply = await run_in_threadpool(companion.agenda, supabase, chat_id)
        else:
            reply = await run_agent_turn(chat_id, text, supabase_client=supabase,
                                         update_id=update.get("update_id"))
    except Exception:
        logger.warning("Telegram request failed")
        reply = "I couldn't finish that request. Check /reminders before retrying."
    if isinstance(reply, tuple):
        await send_telegram_reply(chat_id, *reply)
    else:
        await send_telegram_reply(chat_id, reply)


@app.post("/telegram/webhook")
async def telegram_webhook(
    update: dict,
    background_tasks: BackgroundTasks,
    x_telegram_bot_api_secret_token: Optional[str] = Header(None)
):
    """
    Spec v2 Telegram Webhook Ingress Gateway.
    Requires a secret for actionable updates, acknowledges Telegram immediately with 200 OK,
    and processes message asynchronously in background to prevent webhook connection timeouts.
    """
    if not TELEGRAM_WEBHOOK_SECRET:
        if not any(key in update for key in ("message", "edited_message", "callback_query")):
            return {"status": "ok"}
        raise HTTPException(status_code=503, detail="Telegram webhook is not configured")
    if not secrets.compare_digest((x_telegram_bot_api_secret_token or "").encode(), TELEGRAM_WEBHOOK_SECRET.encode()):
        raise HTTPException(status_code=403, detail="Invalid webhook secret")

    background_tasks.add_task(process_telegram_update, update)
    return {"status": "ok"}

# -------------------------
# Spec v2 Modular Feature API Endpoints
# -------------------------
@app.post("/api/reminders/resolve")
async def api_resolve_reminder(intent_dict: dict, timezone: str = Query("Asia/Kolkata")):
    """F1: Resolve natural-language reminder intent to UTC timestamp"""
    tz = intent_dict.get("timezone") or timezone
    if "text" in intent_dict and "title" not in intent_dict:
        routed = route_user_message(intent_dict["text"])
        if routed.reminder:
            intent = routed.reminder
        else:
            intent = ReminderIntent(title=intent_dict["text"], raw_time_phrase=intent_dict.get("raw_time_phrase", ""))
    else:
        intent = ReminderIntent(**intent_dict)
    target_utc, msg, clarification = resolve_reminder_timing(intent, tz)
    return {
        "target_utc": target_utc.isoformat() if target_utc else None,
        "message": msg,
        "clarification": clarification
    }

@app.post("/api/meds/check")
def api_meds_check(payload: dict):
    """F2: Grounded medication interaction check with OpenFDA"""
    drugs = payload.get("drugs", [])
    confirmed = bool(payload.get("user_confirmed", False))
    res = check_medication_interaction(drugs, user_confirmed_pairs=confirmed)
    return {
        "status": res.status,
        "drugs": [d.dict() for d in res.drugs_resolved],
        "claims": [c.dict() for c in res.claims],
        "notes": res.notes,
        "safe_response": res.get_safe_response()
    }

@app.post("/api/journal/parse")
async def api_journal_parse(payload: dict):
    """F3: Parse shorthand journal text into structured entries"""
    text = payload.get("text", "")
    entries = parse_quick_journal_text(text)
    return {"entries": [e.dict() for e in entries]}

@app.post("/api/journal/stats")
async def api_journal_stats(payload: dict):
    """F3: Calculate honest statistical summaries with minimum n=10 guardrail"""
    entries = payload.get("entries", [])
    stats = compute_honest_journal_statistics(entries)
    return stats

@app.post("/api/scheduler/verify-callback")
async def api_verify_callback(payload: dict):
    """Section 9: Verify signed HMAC callback payload"""
    token = payload.get("token", "")
    is_valid, rem_id, action = verify_callback_payload(token)
    return {
        "is_valid": is_valid,
        "reminder_id": rem_id,
        "action": action
    }

# -------------------------
# Pharmacy Bills, Context & Privacy Controls
# -------------------------
def _require_user(authorization: Optional[str]) -> tuple[str, Optional[str]]:
    """Verify Supabase JWT from Authorization header and return (user_id, email)."""
    if not supabase or not supabase_initialized:
        raise HTTPException(status_code=503, detail="Database is not configured")
    if not authorization or not authorization.startswith("Bearer ") or not authorization[7:].strip():
        raise HTTPException(status_code=401, detail="Missing authentication token")

    token = authorization.replace("Bearer ", "", 1).strip()
    try:
        user_resp = supabase.auth.get_user(token)
        user_obj = getattr(user_resp, "user", None)
        if not user_obj or not getattr(user_obj, "id", None):
            raise HTTPException(status_code=401, detail="Invalid or expired session")
        return str(user_obj.id), getattr(user_obj, "email", None)
    except HTTPException:
        raise
    except Exception as err:
        logger.warning("Session verification failed")
        raise HTTPException(status_code=401, detail="Invalid or expired session")


def _require_user_id(authorization: Optional[str]) -> str:
    user_id, _ = _require_user(authorization)
    return user_id


def _telegram_settings(uid):
    rows = supabase.table("users").select("telegram_chat_id,auto_checkin").eq("id", uid).limit(1).execute().data
    return rows[0] if rows and rows[0].get("telegram_chat_id") else None


@app.get("/api/reminders")
def reminder_summary(visit: Optional[str] = None, authorization: Optional[str] = Header(None)):
    uid = _require_user_id(authorization)
    settings = _telegram_settings(uid)
    if not settings:
        return {"connected": False, "upcoming": [], "recent": []}
    if visit and not is_valid_uuid(visit):
        raise HTTPException(400, "Invalid consultation.")
    query = (supabase.table("reminder_cards")
              .select("response,due_at,responded_at,reminders!inner(title,user_id,consultation_id)")
              .eq("reminders.user_id", uid).not_.is_("sent_at","null")
              )
    if visit:
        query = query.eq("reminders.consultation_id", visit)
    recent = query.order("due_at", desc=True).limit(8).execute().data
    return {"connected": True, "automatic": settings.get("auto_checkin", False),
            "upcoming": companion.upcoming(supabase, uid, visit=visit), "recent": recent}


@app.put("/api/reminders/checkins")
def set_checkins(payload: dict, authorization: Optional[str] = Header(None)):
    uid = _require_user_id(authorization)
    enabled = payload.get("enabled")
    if type(enabled) is not bool:
        raise HTTPException(400, "Choose whether to enable check-ins.")
    saved = (supabase.table("users").update({"auto_checkin":enabled}).eq("id",uid)
             .not_.is_("telegram_chat_id","null").execute().data)
    if not saved:
        raise HTTPException(409, "Connect Telegram first.")
    return {"automatic": enabled}


@app.post("/api/reminders")
def visit_reminder(payload: dict, authorization: Optional[str] = Header(None)):
    uid = _require_user_id(authorization)
    visit, purpose = payload.get("consultation_id"), payload.get("purpose")
    if not is_valid_uuid(visit) or not isinstance(purpose, str) or purpose not in companion.TITLES:
        raise HTTPException(400, "Choose a visit and reminder type.")
    try:
        when = companion.parse_time(str(payload.get("when")))
        if when <= companion.utcnow():
            raise ValueError()
    except ValueError:
        raise HTTPException(400, "Choose a future time.")
    days = payload.get("days", 1)
    if type(days) is not int or not 1 <= days <= (365 if purpose == "medicine" else 1):
        raise HTTPException(400, "Invalid duration.")
    try:
        zone = ZoneInfo(str(payload.get("zone", "UTC")))
    except (ZoneInfoNotFoundError, ValueError):
        raise HTTPException(400, "Invalid time zone.")
    rule = companion.daily_rule(when, zone, days) if days > 1 else None
    owned = (supabase.table("consultations").select("id").eq("user_id", uid)
             .eq("id", visit).limit(1).execute().data)
    if not owned:
        raise HTTPException(404, "Consultation unavailable.")
    if not _telegram_settings(uid):
        raise HTTPException(409, "Connect Telegram first.")
    try:
        saved = companion.create(supabase, uid, companion.TITLES[purpose], when, purpose=purpose,
                                 visit=visit, zone=str(zone), rule=rule)
    except Exception as exc:
        if getattr(exc, "code", None) == "23505":
            raise HTTPException(409, "This reminder is already scheduled.")
        raise HTTPException(503, "Could not save reminder.")
    return {"id": saved["id"]}


@app.delete("/api/reminders/{rid}")
def cancel_reminder(rid: str, authorization: Optional[str] = Header(None)):
    uid = _require_user_id(authorization)
    if not is_valid_uuid(rid):
        raise HTTPException(400, "Invalid reminder.")
    _, completed = reminder_columns(supabase)
    rows = (supabase.table("reminders").update({"status":completed}).eq("id",rid)
            .eq("user_id",uid).eq("status","active").execute().data)
    if not rows:
        raise HTTPException(404, "Reminder no longer active.")
    return {"cancelled": True}


@app.post("/api/telegram/link")
def create_telegram_link(authorization: Optional[str] = Header(None)):
    user_id, email = _require_user(authorization)
    if not TELEGRAM_WEBHOOK_SECRET or not TELEGRAM_BOT_TOKEN:
        raise HTTPException(status_code=503, detail="Telegram is not configured")
    token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    supabase.table("users").upsert(
        {"id": user_id, "email": email or f"{user_id}@medly.local"}, ignore_duplicates=True
    ).execute()
    supabase.table("link_tokens").delete().eq("user_id", user_id).execute()
    supabase.table("link_tokens").insert({
        "user_id": user_id, "token": token, "expires_at": (now + timedelta(minutes=5)).isoformat(),
    }).execute()
    return {"token": token}


def _consume_link(token: str, chat_id: int) -> bool:
    if not supabase_initialized or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        return False
    try:
        # DELETE ... RETURNING allows only one caller to consume a live token.
        result = (supabase.table("link_tokens").delete().eq("token", token)
                  .gt("expires_at", datetime.now(timezone.utc).isoformat()).execute())
        if not result.data:
            return False
        linked = (supabase.table("users").update({"telegram_chat_id": str(chat_id)})
                  .eq("id", result.data[0]["user_id"]).execute())
        return bool(linked.data)
    except Exception:
        logger.warning("Telegram account link failed")
        return False


def _owned_bill_path(user_id: str, path: str) -> bool:
    return isinstance(path, str) and bool(re.fullmatch(re.escape(user_id) + r"/[a-zA-Z0-9_-]+\.(?:jpg|jpeg|png|webp)", path))


def _add_bill_previews(user_id: str, records: list) -> None:
    paths = {rec["image_path"] for rec in records if _owned_bill_path(user_id, rec.get("image_path"))}
    urls = {}
    if paths:
        try:
            signed = supabase.storage.from_("pharmacy-bills").create_signed_urls(sorted(paths), 3600)
            urls = {item["path"]: item.get("signedURL") or item.get("signedUrl")
                    for item in signed if not item.get("error") and item.get("path") in paths}
        except Exception:
            logger.warning("Bill previews temporarily unavailable")
    for rec in records:
        rec["preview_url"] = urls.get(rec.get("image_path")) or rec.get("image_data_url")


def _sign_bill_image(image_path: Optional[str], fallback_url: Optional[str] = None) -> Optional[str]:
    if image_path and supabase and supabase_initialized:
        try:
            signed = supabase.storage.from_("pharmacy-bills").create_signed_url(image_path, 3600)
            if isinstance(signed, dict):
                return signed.get("signedURL") or signed.get("signedUrl") or fallback_url
        except Exception as err:
            logger.debug(f"Could not sign bill image {image_path}: {err}")
    return fallback_url


@app.post("/api/pharmacy/scan")
def scan_pharmacy_bill(
    image: UploadFile = File(...),
    authorization: Optional[str] = Header(None),
):
    """Run OCR + structured JSON extraction on an uploaded pharmacy bill image."""
    user_id = _require_user_id(authorization)

    if image.content_type not in ALLOWED_IMAGE_TYPES:
        raise HTTPException(status_code=400, detail="Only JPEG, PNG, or WebP images are supported")

    raw_bytes = image.file.read(MAX_IMAGE_SIZE_BYTES + 1)
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Empty image uploaded")
    if len(raw_bytes) > MAX_IMAGE_SIZE_BYTES:
        raise HTTPException(status_code=413, detail="Image exceeds 10 MB limit")

    # Resize large phone photos for fast, reliable OCR while keeping original bytes for storage
    try:
        import io
        from PIL import Image, ImageOps
        with Image.open(io.BytesIO(raw_bytes)) as img:
            if Image.MIME.get(img.format) != image.content_type or img.width * img.height > 32_000_000:
                raise ValueError("Invalid image")
            img.draft("RGB", (1600, 1600))
            img = ImageOps.exif_transpose(img).convert("RGB")
            img.thumbnail((1600, 1600))
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=88)
            ocr_encoded = base64.b64encode(buf.getvalue()).decode("utf-8")
    except (OSError, ValueError, Image.DecompressionBombError):
        raise HTTPException(status_code=400, detail="Upload a readable JPEG, PNG or WebP bill photo.")

    parsed = extract_bill_data(ocr_encoded)
    if not any(parsed.values()):
        raise HTTPException(status_code=502, detail="Could not read this bill. Retry with a clearer photo.")

    ext = "jpg"
    if image.content_type == "image/png":
        ext = "png"
    elif image.content_type == "image/webp":
        ext = "webp"

    image_path = f"{user_id}/{uuid.uuid4().hex}.{ext}"
    stored_path = None
    preview_url = None
    image_data_url = None

    try:
        supabase.storage.from_("pharmacy-bills").upload(
            path=image_path,
            file=raw_bytes,
            file_options={"content-type": image.content_type or "image/jpeg"},
        )
        stored_path = image_path
        preview_url = _sign_bill_image(stored_path)
    except Exception as storage_err:
        logger.warning("Storage unavailable, using inline bill image")
        encoded = base64.b64encode(raw_bytes).decode("ascii")
        mime = image.content_type or "image/jpeg"
        image_data_url = f"data:{mime};base64,{encoded}"
        preview_url = image_data_url

    return {
        "pharmacy_name": parsed.get("pharmacy_name"),
        "bill_date": parsed.get("bill_date"),
        "doctor_name": parsed.get("doctor_name"),
        "symptom_or_diagnosis": parsed.get("symptom_or_diagnosis"),
        "notes": parsed.get("notes"),
        "medicines": parsed.get("medicines", []),
        "raw_ocr_text": parsed.get("raw_ocr_text", ""),
        "image_path": stored_path,
        "image_data_url": image_data_url,
        "preview_url": preview_url,
    }


@app.get("/api/pharmacy/records")
def list_pharmacy_records(authorization: Optional[str] = Header(None)):
    """Fetch only the authenticated user's pharmacy & consultation records."""
    user_id = _require_user_id(authorization)
    res = (
        supabase.table("pharmacy_records")
        .select("*")
        .eq("user_id", user_id)
        .order("bill_date", desc=True)
        .order("created_at", desc=True)
        .execute()
    )
    records = res.data or []
    _add_bill_previews(user_id, records)
    return {"records": records}


@app.post("/api/pharmacy/records")
def save_pharmacy_record(payload: dict, authorization: Optional[str] = Header(None)):
    """Save user-confirmed medicines, original image reference, and consultation context."""
    user_id, user_email = _require_user(authorization)

    if payload.get("image_path") and not _owned_bill_path(user_id, payload["image_path"]):
        raise HTTPException(status_code=400, detail="Invalid bill image reference")
    symptom = (payload.get("symptom_or_diagnosis") or "").strip()
    if not symptom:
        raise HTTPException(status_code=400, detail="Symptom or diagnosis is required")

    raw_meds = payload.get("medicines") or []
    cleaned_meds = []
    for m in raw_meds:
        if not isinstance(m, dict):
            continue
        name = str(m.get("name") or "").strip()
        if not name:
            continue
        cleaned_meds.append({
            "name": name,
            "strength": str(m.get("strength") or "").strip(),
            "quantity": str(m.get("quantity") or "").strip(),
        })

    # Ensure user row exists without violating NOT NULL email constraint
    existing_user = supabase.table("users").select("id,telegram_chat_id").eq("id", user_id).limit(1).execute()
    if not existing_user.data:
        supabase.table("users").insert({
            "id": user_id,
            "email": user_email or f"{user_id}@medly.local",
        }).execute()

    bill_date = (payload.get("bill_date") or "").strip() or None
    record_row = {
        "user_id": user_id,
        "doctor_name": (payload.get("doctor_name") or "").strip() or None,
        "symptom_or_diagnosis": symptom,
        "notes": (payload.get("notes") or "").strip() or None,
        "pharmacy_name": (payload.get("pharmacy_name") or "").strip() or None,
        "bill_date": bill_date,
        "medicines": cleaned_meds,
        "image_path": payload.get("image_path") or None,
        "image_data_url": payload.get("image_data_url") or None,
    }

    inserted = supabase.table("pharmacy_records").insert(record_row).execute()
    saved = (inserted.data or [record_row])[0]
    saved["preview_url"] = _sign_bill_image(saved.get("image_path"), saved.get("image_data_url"))

    return {"record": saved}


@app.delete("/api/pharmacy/records/{record_id}")
def delete_pharmacy_record(record_id: str, authorization: Optional[str] = Header(None)):
    """Delete a single pharmacy record owned by the authenticated user."""
    user_id = _require_user_id(authorization)
    if not is_valid_uuid(record_id):
        raise HTTPException(status_code=400, detail="Invalid record ID")

    existing = (
        supabase.table("pharmacy_records")
        .select("id, image_path")
        .eq("id", record_id)
        .eq("user_id", user_id)
        .limit(1)
        .execute()
    )
    if not existing.data:
        raise HTTPException(status_code=404, detail="Record not found")

    img_path = existing.data[0].get("image_path")
    if _owned_bill_path(user_id, img_path):
        try:
            supabase.storage.from_("pharmacy-bills").remove([img_path])
        except Exception as err:
            logger.debug(f"Could not delete storage file {img_path}: {err}")

    supabase.table("pharmacy_records").delete().eq("id", record_id).eq("user_id", user_id).execute()
    return {"deleted": True, "id": record_id}


@app.post("/api/pharmacy/search")
def search_pharmacy_history(payload: dict, authorization: Optional[str] = Header(None)):
    """Semantic search across the authenticated user's own pharmacy & consultation records."""
    user_id = _require_user_id(authorization)
    query = (payload.get("query") or "").strip()
    res = (
        supabase.table("pharmacy_records")
        .select("*")
        .eq("user_id", user_id)
        .order("bill_date", desc=True)
        .order("created_at", desc=True)
        .limit(50)
        .execute()
    )
    records = res.data or []
    result = semantic_search_records(records, query)
    _add_bill_previews(user_id, result.get("matches") or [])
    return result


@app.get("/api/profile")
def get_user_profile(authorization: Optional[str] = Header(None)):
    """Load the authenticated user's profile and preferences (service-role scoped)."""
    user_id = _require_user_id(authorization)
    if not supabase_initialized:
        raise HTTPException(status_code=503, detail="Database unavailable")

    res = (
        supabase.table("users")
        .select("id, email, first_name, last_name, timezone, telegram_chat_id, auto_checkin")
        .eq("id", user_id)
        .limit(1)
        .execute()
    )
    row = res.data[0] if res.data else None

    if not row:
        inserted = (
            supabase.table("users")
            .insert({"id": user_id, "timezone": "Asia/Kolkata"})
            .execute()
        )
        row = inserted.data[0] if inserted.data else {"id": user_id, "timezone": "Asia/Kolkata"}

    first_name = (row.get("first_name") or "").strip()
    last_name = (row.get("last_name") or "").strip()
    if not first_name and not last_name:
        try:
            prof = (
                supabase.table("profiles")
                .select("full_name, email")
                .eq("id", user_id)
                .limit(1)
                .execute()
            )
            if prof.data:
                full = (prof.data[0].get("full_name") or "").strip()
                if full:
                    parts = full.split(None, 1)
                    first_name = parts[0]
                    last_name = parts[1] if len(parts) > 1 else ""
                if not row.get("email") and prof.data[0].get("email"):
                    row["email"] = prof.data[0]["email"]
        except Exception:
            pass

    return {
        "id": user_id,
        "email": row.get("email") or "",
        "first_name": first_name,
        "last_name": last_name,
        "timezone": row.get("timezone") or "Asia/Kolkata",
        "telegram_connected": bool(row.get("telegram_chat_id")),
        "auto_checkin": bool(row.get("auto_checkin", False)),
    }


@app.put("/api/profile")
def update_user_profile(payload: dict, authorization: Optional[str] = Header(None)):
    """Update the authenticated user's profile and timezone preferences."""
    user_id = _require_user_id(authorization)
    if not supabase_initialized:
        raise HTTPException(status_code=503, detail="Database unavailable")

    first_name = str(payload.get("first_name") or "").strip()[:80]
    last_name = str(payload.get("last_name") or "").strip()[:80]
    email = str(payload.get("email") or "").strip()[:254]
    tz = str(payload.get("timezone") or "Asia/Kolkata").strip()

    try:
        ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid timezone selected.")

    if email and ("@" not in email or "." not in email.split("@", 1)[1]):
        raise HTTPException(status_code=400, detail="Please enter a valid email address.")

    update_fields = {
        "id": user_id,
        "first_name": first_name,
        "last_name": last_name,
        "timezone": tz,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    if email:
        update_fields["email"] = email

    saved = supabase.table("users").upsert(update_fields).execute()
    row = saved.data[0] if saved.data else update_fields

    full_name = " ".join(p for p in (first_name, last_name) if p).strip()
    try:
        prof_fields = {"id": user_id, "full_name": full_name, "updated_at": datetime.now(timezone.utc).isoformat()}
        if email:
            prof_fields["email"] = email
        supabase.table("profiles").upsert(prof_fields).execute()
    except Exception:
        pass

    return {
        "id": user_id,
        "email": row.get("email") or email,
        "first_name": first_name,
        "last_name": last_name,
        "timezone": tz,
        "telegram_connected": bool(row.get("telegram_chat_id")),
        "auto_checkin": bool(row.get("auto_checkin", False)),
    }


@app.delete("/api/user/data")
def erase_user_data(authorization: Optional[str] = Header(None)):
    """Permanently delete all records and uploaded bill images for the authenticated user."""
    user_id = _require_user_id(authorization)
    result = delete_all_user_data(supabase, user_id)
    if not result.get("deleted"):
        raise HTTPException(status_code=500, detail=result.get("error", "Failed to delete user data"))
    return result

if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", 8000))
    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=port,
        reload=True,
        app_dir=str(BACKEND_DIR),
        reload_dirs=[str(BACKEND_DIR)]
    )
