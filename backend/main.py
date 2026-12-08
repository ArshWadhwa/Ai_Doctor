from fastapi import FastAPI, Form, UploadFile, File, HTTPException, Query, BackgroundTasks, Header
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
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
from supabase import create_client, Client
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
from brain_of_doc import encode_image, analyze_image_with_query, analyze_text_only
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
from scheduler.tick import evaluate_due_reminder, apply_snooze_action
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
        # Remove proxy-related environment variables that might interfere
        proxy_vars = ['HTTP_PROXY', 'HTTPS_PROXY', 'http_proxy', 'https_proxy']
        for var in proxy_vars:
            if var in os.environ:
                del os.environ[var]
        
        from supabase import create_client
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
        return
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            payload = {
                "chat_id": chat_id,
                "text": text
            }
            if reply_markup:
                payload["reply_markup"] = reply_markup
            await client.post(
                f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
                json=payload
            )
    except Exception as e:
        logger.error(f"Error sending Telegram message to {chat_id}: {e}")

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
        logger.debug(f"Chat action failed: {e}")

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

        raw_analysis = analyze_image_with_query(vision_prompt, encoded_image=encoded_image)
        
        # Post-generation deterministic safety validator
        ctx = ValidationContext(is_medication_query=False, has_valid_source_id=False)
        val = validate_output(raw_analysis, ctx)
        safe_response = val.sanitized_text if val.is_valid else raw_analysis

        reply_msg = f"🩺 **Visual Health Analysis**\n\n{safe_response}"
        await send_telegram_reply(chat_id, reply_msg)
        logger.info(f"Delivered Telegram photo analysis to chat {chat_id}")

    except Exception as e:
        logger.error(f"Error handling Telegram photo for {chat_id}: {e}")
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
        logger.error(f"Error answering Telegram callback query {callback_query_id}: {e}")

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
        logger.error(f"Error editing Telegram message {message_id} in {chat_id}: {e}")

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

print(f"Environment ALLOWED_ORIGINS: {os.getenv('ALLOWED_ORIGINS')}")
print(f"Final allowed CORS origins: {all_origins}")

# Configure CORS with regex support for any localhost/127.0.0.1 port and Netlify previews
app.add_middleware(
    CORSMiddleware,
    allow_origins=all_origins,
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:[0-9]+)?$|^https://.*\.netlify\.app$",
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
        "database": "connected" if supabase_initialized else "disconnected",
        "ai_engine": "operational" if bool(OPENROUTER_API_KEY) else "unconfigured",
        "timestamp": datetime.now().isoformat()
    }


@app.post("/transcribe-audio")
async def transcribe_audio(audio: UploadFile = File(...)):
    """Transcribe audio to text using Groq API with size validation"""
    temp_audio_path = None
    try:
        content = await audio.read()
        if len(content) > MAX_AUDIO_SIZE_BYTES:
            raise HTTPException(
                status_code=413, 
                detail=f"Audio file exceeds maximum size of {MAX_AUDIO_SIZE_BYTES // (1024 * 1024)}MB"
            )
        if len(content) == 0:
            raise HTTPException(status_code=400, detail="Uploaded audio file is empty")
        
        with tempfile.NamedTemporaryFile(delete=False, suffix=".wav") as temp_audio:
            temp_audio.write(content)
            temp_audio_path = temp_audio.name
        
        transcription = transcribe_with_groq(
            GROQ_API_KEY=os.environ.get("GROQ_API_KEY"),
            audio_filepath=temp_audio_path,
            stt_model="whisper-large-v3"
        )
        return {"transcription": transcription}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Audio transcription error: {e}")
        raise HTTPException(status_code=500, detail="Transcription failed")
    finally:
        if temp_audio_path and os.path.exists(temp_audio_path):
            try:
                os.unlink(temp_audio_path)
            except Exception:
                pass

@app.post("/analyze-image")
async def analyze_image(
    image: UploadFile = File(...),
    transcription: str = ""
):
    """Analyze medical image with optional audio transcription and size limits"""
    temp_image_path = None
    try:
        if not image.content_type or image.content_type.lower() not in ALLOWED_IMAGE_TYPES:
            raise HTTPException(status_code=400, detail="Invalid image type. Please upload a JPEG, PNG, or WebP image.")
            
        content = await image.read()
        if len(content) > MAX_IMAGE_SIZE_BYTES:
            raise HTTPException(
                status_code=413, 
                detail=f"Image file exceeds maximum size of {MAX_IMAGE_SIZE_BYTES // (1024 * 1024)}MB"
            )
        if len(content) == 0:
            raise HTTPException(status_code=400, detail="Uploaded image is empty")

        if transcription and len(transcription) > MAX_TEXT_INPUT_LENGTH:
            transcription = transcription[:MAX_TEXT_INPUT_LENGTH]

        file_ext = ".jpg"
        if "png" in image.content_type.lower():
            file_ext = ".png"
        elif "webp" in image.content_type.lower():
            file_ext = ".webp"

        with tempfile.NamedTemporaryFile(delete=False, suffix=file_ext) as temp_image:
            temp_image.write(content)
            temp_image_path = temp_image.name
        
        full_prompt = system_prompt + transcription if transcription else system_prompt
        analysis = analyze_image_with_query(
            full_prompt,
            "meta-llama/llama-4-scout-17b-16e-instruct",
            encode_image(temp_image_path)
        )
        return {"analysis": clean_medical_text(analysis)}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Image analysis error: {e}")
        raise HTTPException(status_code=500, detail="Analysis failed")
    finally:
        if temp_image_path and os.path.exists(temp_image_path):
            try:
                os.unlink(temp_image_path)
            except Exception:
                pass

@app.post("/text-to-speech")
async def convert_text_to_speech(text_input: dict):
    """Convert text to speech using ElevenLabs or gTTS fallback with length limits"""
    try:
        text = text_input.get("text", "")
        if not text or not isinstance(text, str):
            raise HTTPException(status_code=400, detail="Text is required")
        
        if len(text) > MAX_TEXT_INPUT_LENGTH:
            text = text[:MAX_TEXT_INPUT_LENGTH]
        
        cleanup_old_audio_files()

        filename = f"tts_{uuid.uuid4().hex[:10]}.mp3"
        output_path = os.path.join(AUDIO_DIR, filename)
        text_to_speech_elevenLabs(input_text=text, output_filepath=output_path)
        
        return FileResponse(
            path=output_path,
            media_type="audio/mpeg",
            filename="doctor_response.mp3"
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Text-to-speech error: {e}")
        raise HTTPException(status_code=500, detail="TTS generation failed")

@app.post("/medical-consultation")
async def medical_consultation(
    image: UploadFile = File(None),
    audio: UploadFile = File(None),
    text_input: str = Form(None),
    user_id: str = Form(None)
):
    """Complete medical consultation with image, audio, or text"""
    temp_audio_path = None
    temp_image_path = None
    
    # Validate user_id format if provided
    if user_id:
        user_id = user_id.strip()
        if not is_valid_uuid(user_id):
            logger.warning("Unrecognized user_id format; omitting user association")
            user_id = None

    try:
        transcription = ""
        analysis = ""
        
        # ✅ Priority 1: Text input
        if text_input:
            if len(text_input) > MAX_TEXT_INPUT_LENGTH:
                raise HTTPException(status_code=400, detail=f"Text input exceeds maximum limit of {MAX_TEXT_INPUT_LENGTH} characters")
            transcription = text_input.strip()
            logger.info("Text input received for consultation")
        
        # ✅ Priority 2: Audio transcription
        elif audio:
            try:
                audio_content = await audio.read()
                if len(audio_content) > MAX_AUDIO_SIZE_BYTES:
                    raise HTTPException(status_code=413, detail=f"Audio exceeds size limit of {MAX_AUDIO_SIZE_BYTES // (1024 * 1024)}MB")
                if len(audio_content) == 0:
                    raise HTTPException(status_code=400, detail="Uploaded audio file is empty")

                with tempfile.NamedTemporaryFile(delete=False, suffix=".wav", mode='wb') as temp_audio:
                    temp_audio.write(audio_content)
                    temp_audio.flush()
                    temp_audio_path = temp_audio.name
                
                transcription = transcribe_with_groq(
                    GROQ_API_KEY=os.environ.get("GROQ_API_KEY"),
                    audio_filepath=temp_audio_path,
                    stt_model="whisper-large-v3"
                )
                logger.info("Audio transcription completed successfully")
            except HTTPException:
                raise
            except Exception as audio_error:
                logger.error(f"Audio transcription failed: {audio_error}")
                raise HTTPException(status_code=400, detail="Audio transcription failed")
            finally:
                if temp_audio_path and os.path.exists(temp_audio_path):
                    try:
                        os.unlink(temp_audio_path)
                    except Exception:
                        pass
        
        # Spec v2: RED-FLAG GATE (runs first, always - zero LLM)
        if transcription:
            red_flag = check_red_flags(transcription)
            if red_flag:
                logger.warning(f"🚨 Red-flag triggered: {red_flag.category} on phrase: '{red_flag.matched_phrase}'")
                return {
                    "transcription": transcription,
                    "analysis": red_flag.emergency_message,
                    "is_emergency": True,
                    "red_flag_category": red_flag.category,
                    "audio_url": None,
                    "consultation_id": None,
                    "saved_to_database": False
                }

        # Handle image analysis if provided
        if image:
            try:
                if not image.content_type or image.content_type.lower() not in ALLOWED_IMAGE_TYPES:
                    raise HTTPException(status_code=400, detail="Invalid image type. Please upload a JPEG, PNG, or WebP image.")
                
                image_content = await image.read()
                if len(image_content) > MAX_IMAGE_SIZE_BYTES:
                    raise HTTPException(status_code=413, detail=f"Image exceeds size limit of {MAX_IMAGE_SIZE_BYTES // (1024 * 1024)}MB")
                if len(image_content) == 0:
                    raise HTTPException(status_code=400, detail="Uploaded image is empty")

                file_ext = ".jpg"
                if "png" in image.content_type.lower():
                    file_ext = ".png"
                elif "webp" in image.content_type.lower():
                    file_ext = ".webp"
                
                with tempfile.NamedTemporaryFile(delete=False, suffix=file_ext, mode='wb') as temp_image:
                    temp_image.write(image_content)
                    temp_image.flush()
                    temp_image_path = temp_image.name
                
                file_size = len(image_content)
                logger.info(f"Analyzing image from: {temp_image_path} (size: {file_size} bytes, type: {image.content_type})")
                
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
                
                # Try to encode the image
                try:
                    encoded_image = encode_image(temp_image_path)
                    if not encoded_image:
                        raise ValueError("Image encoding returned empty result")
                    logger.info(f"✓ Image encoded successfully (base64 length: {len(encoded_image)})")
                except Exception as encode_error:
                    logger.error(f"✗ Image encoding failed: {encode_error}")
                    raise HTTPException(status_code=400, detail=f"Failed to encode image. Please try a different image format: {str(encode_error)}")
                
                # Analyze the image
                analysis = analyze_image_with_query(
                    full_prompt,
                    "meta-llama/llama-4-scout-17b-16e-instruct",
                    encoded_image
                )
                
                logger.info(f"✓ Image analysis received: {analysis[:150]}...")
                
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
                    logger.warning(f"⚠ Non-medical image detected: {analysis[:100]}")
                    raise HTTPException(
                        status_code=400,
                        detail="This image does not appear to show a medical condition. Please upload an image showing symptoms, wounds, rashes, or health concerns for consultation."
                    )
                
                logger.info(f"✓ Image validated as medical content")
                
            except HTTPException:
                raise
            except Exception as image_error:
                logger.error(f"✗ Image analysis failed: {image_error}")
                logger.error(f"   Error type: {type(image_error).__name__}")
                logger.error(f"   Error details: {repr(image_error)}")
                
                # Provide more specific error message
                error_msg = str(image_error)
                if "invalid image data" in error_msg.lower():
                    raise HTTPException(status_code=400, detail="The uploaded image format is not supported. Please try a JPEG or PNG image.")
                else:
                    raise HTTPException(status_code=500, detail=f"Image analysis failed: {str(image_error)}")
            finally:
                if temp_image_path and os.path.exists(temp_image_path):
                    try:
                        os.unlink(temp_image_path)
                    except:
                        pass
        
        # ✅ Handle text-only or voice-only consultation (no image)
        elif transcription:
            try:
                # ✅ FIXED: Properly replace the placeholder with actual symptoms
                full_prompt = voice_only_prompt.replace("[transcribed_symptoms]", transcription)
                logger.info(f"✓ Formatted text-only prompt: {full_prompt[:200]}...")
                
                analysis = clean_medical_text(analyze_text_only(full_prompt))
                logger.info(f"✓ Text/Voice-only analysis successful: {analysis[:100]}...")
            except Exception as text_error:
                logger.error(f"✗ Text analysis failed: {text_error}")
                raise HTTPException(status_code=500, detail=f"Text analysis failed: {str(text_error)}")
        
        # Ensure analysis is sanitized of any asterisks and passes Output Validator
        if analysis:
            # Spec v2: Output Validator
            validation_res = validate_output(analysis)
            if not validation_res.is_valid:
                logger.warning(f"Output validator flagged draft response: {validation_res.rejection_reasons}")
                analysis = validation_res.sanitized_text
            else:
                analysis = clean_medical_text(analysis)

        # ✅ Updated validation
        if not analysis and not transcription:
            raise HTTPException(
                status_code=400, 
                detail="Please provide symptoms via text, voice recording, or medical image"
            )
        
        # Save consultation to database if Supabase is available
        consultation_id = None
        if supabase and user_id and analysis:
            try:
                consultation_data = {
                    "user_id": user_id,
                    "transcription": transcription,
                    "analysis": analysis,
                    "created_at": datetime.now().isoformat(),
                    "has_image": image is not None,
                    "has_audio": audio is not None
                }
                
                result = supabase.table("consultations").insert(consultation_data).execute()
                consultation_id = result.data[0].get("id") if result.data else None
                logger.info(f"✓ Consultation saved to database. ID: {consultation_id}")
            except Exception as db_error:
                logger.error(f"✗ Failed to save consultation to database: {db_error}")
                # Continue anyway - don't fail the consultation
        else:
            logger.warning(f"⚠ Consultation not saved - Supabase: {bool(supabase)}, UserID: {bool(user_id)}, Analysis: {bool(analysis)}")
        
        # Generate audio response
        # Generate audio response
        audio_filename = None
        if analysis:
            try:
                cleanup_old_audio_files()
                audio_filename = f"response_{uuid.uuid4().hex[:10]}.mp3"
                full_audio_path = os.path.join(AUDIO_DIR, audio_filename)
                text_to_speech_elevenLabs(input_text=analysis, output_filepath=full_audio_path)
                logger.info(f"✓ Audio response generated: {audio_filename}")
            except Exception as tts_error:
                logger.error(f"✗ Text-to-speech failed: {tts_error}")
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
    except Exception as e:
        logger.error(f"✗ Medical consultation error: {e}")
        logger.error(f"   Error type: {type(e).__name__}")
        logger.error(f"   Error details: {repr(e)}")
        raise HTTPException(status_code=500, detail=f"Consultation failed: {str(e)}")

@app.get("/medical-consultation")
async def medical_consultation_get(
    user_id: str = Query(..., description="User ID"),
    limit: int = Query(10, ge=1, le=50, description="Number of records to fetch")
):
    """Fetch medical consultation records scoped strictly to the requesting user"""
    if not is_valid_uuid(user_id):
        raise HTTPException(status_code=400, detail="Invalid user_id format")
    
    try:
        if not supabase or not supabase_initialized:
            raise HTTPException(status_code=503, detail="Database not configured")
        
        response = supabase.table("consultations").select("*").eq("user_id", user_id).order("created_at", desc=True).limit(limit).execute()
        return {"consultations": response.data or []}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error fetching consultations: {e}")
        raise HTTPException(status_code=500, detail="Error fetching consultations")

# -------------------------
# Health Insights API Endpoints
# -------------------------
def extract_meaningful_insights(consultations: List[Dict]) -> List[Dict]:
    """Extract clinical conditions, practical recommendations, and precautions from consultation history"""
    if not consultations:
        return []
    
    insights = []
    seen_issues = set()
    
    for c in consultations:
        txt = (c.get("transcription") or "").lower()
        analysis = clean_medical_text(c.get("analysis") or "")
        cid = c.get("id") or str(uuid.uuid4())
        created_at = c.get("created_at") or datetime.now().isoformat()
        
        issue = None
        avoid = "Avoid self-medicating with unprescribed medications. Avoid strenuous physical stress."
        urgency = "medium"
        
        if any(w in txt for w in ["peeth", "back", "lumbar", "spine", "kamar"]):
            issue = "Lumbar Strain & Musculoskeletal Back Pain"
            avoid = "Avoid prolonged sitting on unsupported surfaces (like beds or soft couches). Avoid sudden bending or heavy lifting."
            urgency = "high" if any(w in txt for w in ["bahut", "severe", "zyada", "bad"]) else "medium"
        elif any(w in txt for w in ["headache", "sir dard", "migraine", "head"]):
            issue = "Recurrent Tension Headache & Screen Strain"
            avoid = "Avoid continuous screen time without 20-20-20 breaks. Avoid skipping meals and dehydration."
            urgency = "medium"
        elif any(w in txt for w in ["cough", "cold", "fever", "chills", "throat", "gala"]):
            issue = "Upper Respiratory Viral Infection & Fever"
            avoid = "Avoid cold drinks, chilling exposure, and strenuous workouts during active fever."
            urgency = "high" if "fever" in txt else "medium"
        elif any(w in txt for w in ["chest", "breath", "saans"]):
            issue = "Cardiorespiratory Monitoring"
            avoid = "Avoid physical overexertion. Seek emergency medical care immediately if shortness of breath worsens."
            urgency = "high"
        elif any(w in txt for w in ["stomach", "pet", "acidity", "nausea", "vomit", "gas"]):
            issue = "Gastrointestinal Irritation & Acidity"
            avoid = "Avoid oily, spicy meals, lying down immediately after eating, and excess caffeine."
            urgency = "medium"
        else:
            m = re.search(r'([A-Za-z\s]{4,35}\([A-Z0-9\.\-]+\))', analysis)
            if m:
                issue = m.group(1).strip()
            elif txt:
                clean_symptom = re.sub(r'[^a-zA-Z0-9\s]', '', txt).strip()
                issue = (clean_symptom[:40] + ("..." if len(clean_symptom) > 40 else "")).title()
            else:
                issue = "Clinical Medical Consultation"
        
        if issue in seen_issues:
            continue
        seen_issues.add(issue)
        
        sentences = [s.strip() for s in re.split(r'[.!?\n]+', analysis) if len(s.strip()) > 30]
        advice_candidates = [s for s in sentences if any(k in s.lower() for k in [
            'recommend', 'rest', 'doctor', 'treatment', 'water', 'hydration',
            'support', 'posture', 'relief', 'care', 'compress', 'medicine'
        ])]
        advice = advice_candidates[0] if advice_candidates else (sentences[0] if sentences else "Follow up with a healthcare provider for ongoing assessment.")

        recurrence = sum(1 for other in consultations if issue[:8].lower() in (other.get("transcription") or "").lower() or issue[:8].lower() in (other.get("analysis") or "").lower())
        
        insights.append({
            "id": cid,
            "issue": issue,
            "advice": advice,
            "full_advice": analysis if analysis else advice,
            "symptoms": c.get("transcription") or "",
            "avoid": avoid,
            "urgency": urgency,
            "consultation_count": max(1, recurrence),
            "created_at": created_at
        })
        
        if len(insights) >= 5:
            break
            
    return insights

@app.get("/api/health-insights/{user_id}")
async def get_health_insights_from_consultations(user_id: str):
    """Get personalized health insights and precautions from consultation history"""
    # Clinical baseline guidelines when no prior records exist or user is in demo/guest mode
    baseline_insights = [
        {
            "id": "baseline-1",
            "issue": "Consultation History & Longitudinal Tracking",
            "advice": "Complete your first consultation. Medly will automatically extract diagnosis timelines, recurrence rates, and personalized care plans.",
            "avoid": "Avoid relying solely on general search queries when experiencing acute or worsening symptoms.",
            "urgency": "low",
            "consultation_count": 0,
            "created_at": datetime.now().isoformat()
        },
        {
            "id": "baseline-2",
            "issue": "Ergonomics & Workstation Posture",
            "advice": "Ensure lower lumbar support when sitting for long periods. Take a 2-minute posture break every 45 minutes to prevent spinal fatigue.",
            "avoid": "Avoid sitting unsupported on beds or soft couches for longer than 30 minutes while working on a laptop.",
            "urgency": "medium",
            "consultation_count": 0,
            "created_at": datetime.now().isoformat()
        }
    ]

    if not is_valid_uuid(user_id):
        # Graceful fallback for non-UUID demo/test accounts instead of HTTP 400
        return {
            "insights": baseline_insights,
            "consultation_count": 0,
            "source": "baseline_guidelines"
        }

    try:
        if supabase and supabase_initialized:
            try:
                res = supabase.table("consultations").select("*").eq("user_id", user_id).order("created_at", desc=True).limit(10).execute()
                consultations = res.data or []
                
                if consultations:
                    insights = extract_meaningful_insights(consultations)
                    return {
                        "insights": insights,
                        "consultation_count": len(consultations),
                        "source": "extracted_from_consultations"
                    }
            except Exception as db_err:
                logger.error(f"Error querying consultations for insights: {db_err}")
        
        return {
            "insights": baseline_insights,
            "consultation_count": 0,
            "source": "baseline_guidelines"
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Health insights error: {e}")
        return {"insights": baseline_insights, "consultation_count": 0, "error": str(e), "source": "baseline_guidelines"}

@app.post("/api/health-insights")
async def generate_health_insights_from_consultations(request: dict):
    """Generate or refresh health insights from consultation data"""
    try:
        user_id = (request.get("user_id") or "").strip()
        if not user_id or not is_valid_uuid(user_id):
            return await get_health_insights_from_consultations(user_id or "default")
            
        if supabase and supabase_initialized:
            res = supabase.table("consultations").select("*").eq("user_id", user_id).order("created_at", desc=True).limit(10).execute()
            consultations = res.data or []
            if consultations:
                insights = extract_meaningful_insights(consultations)
                return {
                    "insights": insights,
                    "consultation_count": len(consultations),
                    "source": "extracted_from_consultations"
                }
                
        return await get_health_insights_from_consultations(user_id)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Health insights generation error: {e}")
        return await get_health_insights_from_consultations("default")

@app.post("/api/health-insights/chat")
async def health_insights_chat(request: dict):
    """AI Clinical Assistant that answers questions dynamically based on past consultations or clinical guidance"""
    try:
        user_id = (request.get("user_id") or "").strip()
        message = (request.get("message") or "").strip()
        
        if not message:
            raise HTTPException(status_code=400, detail="Message is required")
            
        if len(message) > MAX_CHAT_MESSAGE_LENGTH:
            message = message[:MAX_CHAT_MESSAGE_LENGTH]
            
        consultations = []
        if user_id and is_valid_uuid(user_id) and supabase and supabase_initialized:
            try:
                res = supabase.table("consultations").select("created_at, transcription, analysis").eq("user_id", user_id).order("created_at", desc=True).limit(10).execute()
                consultations = res.data or []
            except Exception as db_err:
                logger.error(f"Error fetching consultations for chat: {db_err}")
                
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
            reply = clean_medical_text(analyze_text_only(prompt))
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

        reply = clean_medical_text(analyze_text_only(prompt))
        return {"reply": reply}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Health insights chat error: {e}")
        return {"reply": "Sorry, I encountered an issue accessing your records. Please try again."}

@app.delete("/api/health-insights/{insight_id}")
async def delete_health_insight(insight_id: str, user_id: str = Query(...)):
    """Delete a specific health insight - simplified version"""
    if not is_valid_uuid(user_id):
        raise HTTPException(status_code=400, detail="Invalid user_id format")

    return {
        "message": "Insight removed from current session. Generate new insights to refresh.",
        "database_configured": bool(supabase)
    }

@app.api_route("/download-audio/{filename}", methods=["GET", "HEAD"])
async def download_audio(filename: str):
    """Download generated audio file safely with strict path-traversal prevention"""
    # Strict regex: only alphanumeric, hyphen, underscore + .mp3 extension
    if not re.match(r'^[a-zA-Z0-9_\-]+\.mp3$', filename):
        raise HTTPException(status_code=400, detail="Invalid audio filename format")
    
    safe_name = os.path.basename(filename)
    real_audio_dir = os.path.realpath(AUDIO_DIR)
    path_in_dir = os.path.realpath(os.path.join(real_audio_dir, safe_name))
    
    # Path traversal validation: canonical path must start with real_audio_dir
    if not path_in_dir.startswith(real_audio_dir) or not os.path.isfile(path_in_dir):
        raise HTTPException(status_code=404, detail="Audio file not found")
        
    return FileResponse(
        path=path_in_dir,
        media_type="audio/mpeg",
        filename="doctor_response.mp3"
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


@app.api_route("/keepalive", methods=["GET", "POST"])
async def keepalive_ping():
    """Toggle the single Supabase keepalive row (true <-> false) to prevent inactivity pause."""
    toggled = _toggle_supabase_keepalive(force=True)
    return {
        "status": "ok",
        "is_alive": toggled,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@app.api_route("/tick", methods=["GET", "POST"])
async def cron_tick():
    """
    Spec v2 External Cron Tick Endpoint.
    Pings Supabase, keeps backend warm, and dispatches due reminders from the DB queue.
    """
    logger.info("Cron /tick received - processing due queue and keeping service warm")
    db_active = False
    dispatched = 0
    if supabase and supabase_initialized:
        try:
            now_iso = datetime.now(timezone.utc).isoformat()
            due_res = (
                supabase.table("reminders")
                .select("id, user_id, title, kind, rrule, scheduled_for")
                .eq("status", "active")
                .lte("scheduled_for", now_iso)
                .limit(25)
                .execute()
            )
            db_active = True
            for rem in due_res.data or []:
                try:
                    u_res = supabase.table("users").select("telegram_chat_id").eq("id", rem["user_id"]).limit(1).execute()
                    chat_id = u_res.data[0].get("telegram_chat_id") if u_res.data else None
                    next_fire_dt = datetime.now(timezone.utc) + timedelta(days=1)
                    course_finished = False
                    rrule_str = str(rem.get("rrule") or "")
                    if "UNTIL=" in rrule_str:
                        try:
                            until_iso = rrule_str.split("UNTIL=", 1)[1].split(";", 1)[0].strip()
                            until_dt = datetime.fromisoformat(until_iso.replace("Z", "+00:00"))
                            if next_fire_dt > until_dt:
                                course_finished = True
                        except Exception:
                            pass

                    if chat_id:
                        label = f"{rem['title']} (Final dose of your course 🎉)" if (rem.get("kind") == "recurring" and course_finished) else rem["title"]
                        await dispatch_scheduled_reminder(int(chat_id), label, 0)
                        dispatched += 1

                    if rem.get("kind") == "recurring" and not course_finished:
                        supabase.table("reminders").update({"scheduled_for": next_fire_dt.isoformat()}).eq("id", rem["id"]).execute()
                    else:
                        supabase.table("reminders").update({"status": "completed"}).eq("id", rem["id"]).execute()
                        if chat_id and rem.get("kind") == "recurring" and course_finished:
                            check_markup = {
                                "inline_keyboard": [[
                                    {"text": "Yes, Course Ended ✅", "callback_data": "rem_course_ended"},
                                    {"text": "Keep Reminding 🔁", "callback_data": "rem_keep_active"},
                                ]]
                            }
                            await send_telegram_reply(
                                int(chat_id),
                                f"💊 Course Check-in\n\n🎯 Action: {rem['title']}\nIt looks like your prescription course may have ended today. Have you finished this medication?",
                                check_markup,
                            )
                except Exception as rem_err:
                    logger.warning(f"Failed dispatching due reminder {rem.get('id')}: {rem_err}")
        except Exception as e:
            logger.debug(f"Tick Supabase keepalive/queue check: {e}")
        _toggle_supabase_keepalive(force=False)

    return {
        "status": "ok",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "supabase_pinged": db_active,
        "dispatched_reminders": dispatched,
    }

async def dispatch_scheduled_reminder(chat_id: int, title: str, delay_seconds: float):
    """Wait for scheduled delay and actively deliver the reminder message with interactive callback buttons to Telegram"""
    try:
        if delay_seconds > 0:
            await asyncio.sleep(delay_seconds)
        reminder_msg = f"⏰ Scheduled Health Reminder\n\n🎯 Action: {title}\n💡 Time to complete your scheduled health routine!"
        markup = {
            "inline_keyboard": [
                [
                    {"text": "Done ✅", "callback_data": "rem_done"},
                    {"text": "Snooze 15m ⏳", "callback_data": "rem_snooze_15"},
                    {"text": "Skip ❌", "callback_data": "rem_skip"}
                ],
                [
                    {"text": "Course Ended / Stop Alerts 🛑", "callback_data": "rem_course_ended"}
                ]
            ]
        }
        await send_telegram_reply(chat_id, reminder_msg, markup)
        logger.info(f"Delivered scheduled reminder '{title}' to Telegram chat {chat_id}")
    except Exception as e:
        logger.error(f"Error dispatching reminder to {chat_id}: {e}")

async def process_telegram_update(update: dict):
    """
    Spec v2 Telegram Update Background Processor.
    Processes message through:
    1. Interactive Callback Handling (Done, Snooze, Skip) - with toast feedback and in-place card updates
    2. Red-Flag Gate (Rules, No LLM)
    3. Command Dispatcher (/timezone, /export, /help, /privacy, /start link_user_*)
    4. Router LLM & Grounded Feature Tools (F1, F2, F3)
    5. Conversational AI Health Companion (Groq/OpenRouter with Safety Validator)
    """
    # 0. Handle interactive callback buttons (from delivered reminders)
    callback_query = update.get("callback_query")
    if callback_query:
        cb_id = callback_query.get("id")
        cb_data = callback_query.get("data", "")
        cb_msg = callback_query.get("message", {})
        cb_chat = cb_msg.get("chat", {}).get("id")
        cb_msg_id = cb_msg.get("message_id")
        cb_msg_text = cb_msg.get("text", "")

        # Extract task title from message card
        task_title = "Health Routine"
        for line in cb_msg_text.splitlines():
            clean_l = line.strip()
            if clean_l.startswith("🎯 Action:"):
                task_title = clean_l.replace("🎯 Action:", "").strip()
                break
            if clean_l and not clean_l.startswith("⏰") and not clean_l.startswith("💡") and "Reminder" not in clean_l and "Time to complete" not in clean_l:
                task_title = clean_l
                break

        if cb_chat and cb_id:
            now_time = datetime.now().strftime("%I:%M %p")
            empty_markup = {"inline_keyboard": []}

            if cb_data in ["rem_done", "done"]:
                await answer_telegram_callback(cb_id, text="Marked as done! Great job! 🎉")
                if cb_msg_id:
                    updated_card = (
                        f"✅ Task Completed!\n\n"
                        f"🎯 Action: {task_title}\n"
                        f"⏰ Completed at: {now_time}\n\n"
                        f"Awesome job staying consistent with your health habits! 🌟"
                    )
                    await edit_telegram_message(cb_chat, cb_msg_id, updated_card, reply_markup=empty_markup)
                else:
                    await send_telegram_reply(cb_chat, f"✅ Marked as Done: {task_title}! Great job.")

            elif cb_data in ["rem_snooze_15", "snooze_15m"]:
                await answer_telegram_callback(cb_id, text="Snoozed for 15 minutes ⏳")
                snooze_time = (datetime.now() + timedelta(minutes=15)).strftime("%I:%M %p")
                if cb_msg_id:
                    updated_card = (
                        f"⏳ Task Snoozed (15m)\n\n"
                        f"🎯 Action: {task_title}\n"
                        f"⏰ Next alert at: {snooze_time}\n\n"
                        f"Taking a quick pause—I'll check back in with you shortly!"
                    )
                    await edit_telegram_message(cb_chat, cb_msg_id, updated_card, reply_markup=empty_markup)
                asyncio.create_task(dispatch_scheduled_reminder(cb_chat, task_title, 15 * 60))

            elif cb_data in ["rem_skip", "skip"]:
                await answer_telegram_callback(cb_id, text="Task skipped ❌")
                if cb_msg_id:
                    updated_card = (
                        f"⏭️ Task Skipped\n\n"
                        f"🎯 Action: {task_title}\n"
                        f"⏰ Skipped at: {now_time}\n\n"
                        f"No worries at all—consistency is a journey! We'll catch the next routine. 💪"
                    )
                    await edit_telegram_message(cb_chat, cb_msg_id, updated_card, reply_markup=empty_markup)

            elif cb_data == "rem_course_ended":
                await answer_telegram_callback(cb_id, text="Course marked complete — alerts stopped 🛑")
                clean_title = task_title.replace("(Final dose of your course 🎉)", "").strip()
                if supabase and supabase_initialized:
                    try:
                        u_res = supabase.table("users").select("id").eq("telegram_chat_id", str(cb_chat)).limit(1).execute()
                        if u_res.data:
                            uid = u_res.data[0]["id"]
                            active_rems = supabase.table("reminders").select("id, title").eq("user_id", uid).eq("status", "active").execute()
                            for r in active_rems.data or []:
                                if clean_title.lower() in (r.get("title") or "").lower() or (r.get("title") or "").lower() in clean_title.lower():
                                    supabase.table("reminders").update({"status": "completed"}).eq("id", r["id"]).execute()
                    except Exception as err:
                        logger.warning(f"Failed stopping reminder on callback: {err}")
                if cb_msg_id:
                    updated_card = (
                        f"🛑 Course Ended — Alerts Stopped\n\n"
                        f"🎯 Action: {clean_title}\n\n"
                        f"No further alerts will be sent for this medication. Hope you're feeling much better!"
                    )
                    await edit_telegram_message(cb_chat, cb_msg_id, updated_card, reply_markup=empty_markup)

            elif cb_data == "rem_keep_active":
                await answer_telegram_callback(cb_id, text="Extended for 1 more day 🔁")
                clean_title = task_title.replace("(Final dose of your course 🎉)", "").strip()
                if supabase and supabase_initialized:
                    try:
                        u_res = supabase.table("users").select("id").eq("telegram_chat_id", str(cb_chat)).limit(1).execute()
                        if u_res.data:
                            uid = u_res.data[0]["id"]
                            next_day = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
                            rems = supabase.table("reminders").select("id, title").eq("user_id", uid).eq("kind", "recurring").execute()
                            for r in rems.data or []:
                                if clean_title.lower() in (r.get("title") or "").lower() or (r.get("title") or "").lower() in clean_title.lower():
                                    supabase.table("reminders").update({"status": "active", "scheduled_for": next_day}).eq("id", r["id"]).execute()
                    except Exception as err:
                        logger.warning(f"Failed extending reminder on callback: {err}")
                if cb_msg_id:
                    updated_card = (
                        f"🔁 Reminders Extended\n\n"
                        f"🎯 Action: {clean_title}\n\n"
                        f"Got it—I'll keep reminding you tomorrow too."
                    )
                    await edit_telegram_message(cb_chat, cb_msg_id, updated_card, reply_markup=empty_markup)

            elif cb_data == "rem_stop_all_old":
                await answer_telegram_callback(cb_id, text="Previous medication alerts stopped 🛑")
                if supabase and supabase_initialized:
                    try:
                        u_res = supabase.table("users").select("id").eq("telegram_chat_id", str(cb_chat)).limit(1).execute()
                        if u_res.data:
                            supabase.table("reminders").update({"status": "completed"}).eq("user_id", u_res.data[0]["id"]).eq("status", "active").eq("kind", "recurring").execute()
                    except Exception as err:
                        logger.warning(f"Failed stopping old reminders: {err}")
                if cb_msg_id:
                    await edit_telegram_message(
                        cb_chat,
                        cb_msg_id,
                        "🛑 Previous medication reminders stopped.\n\nJust ask me \"remind me of my new meds\" whenever you want alerts for your new prescription!",
                        reply_markup=empty_markup,
                    )

            elif cb_data == "rem_keep_both":
                await answer_telegram_callback(cb_id, text="Keeping existing reminders active ✅")
                if cb_msg_id:
                    await edit_telegram_message(
                        cb_chat,
                        cb_msg_id,
                        "✅ Got it — keeping your existing reminders active alongside your new prescription.",
                        reply_markup=empty_markup,
                    )

            elif cb_data == "confirm_delete_all_data":
                await answer_telegram_callback(cb_id, text="Deleting your data...")
                clear_history(cb_chat)
                deleted = False
                if supabase and supabase_initialized:
                    u_res = supabase.table("users").select("id").eq("telegram_chat_id", str(cb_chat)).limit(1).execute()
                    if u_res.data:
                        delete_all_user_data(supabase, u_res.data[0]["id"])
                        deleted = True
                status_text = (
                    "🗑️ All your Medly records, pharmacy bills, reminders, and chat history have been permanently deleted."
                    if deleted else
                    "🗑️ Your Telegram chat history has been cleared. No linked web account records were found."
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
    if not chat_id:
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
            logger.warning(f"🚨 Telegram Red-flag hit: {red_flag.category} for chat {chat_id}")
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
            # Check for account linking token: /start link_user_<uuid>
            if len(parts) > 1 and parts[1].startswith("link_user_"):
                uid = parts[1].replace("link_user_", "").strip()
                if supabase and supabase_initialized and is_valid_uuid(uid):
                    try:
                        # Free this chat_id from any previously linked account first (UNIQUE constraint)
                        supabase.table("users").update({"telegram_chat_id": None}).eq("telegram_chat_id", str(chat_id)).execute()
                        existing = supabase.table("users").select("id").eq("id", uid).limit(1).execute()
                        if existing.data:
                            supabase.table("users").update({
                                "telegram_chat_id": str(chat_id),
                                "telegram_notifications_enabled": True,
                            }).eq("id", uid).execute()
                        else:
                            supabase.table("users").insert({
                                "id": uid,
                                "email": f"{uid}@medly.local",
                                "telegram_chat_id": str(chat_id),
                                "telegram_notifications_enabled": True,
                            }).execute()
                        link_msg = "🎉 Medly Account Linked! Your Telegram chat is now synchronized with your web health dashboard and pharmacy history."
                    except Exception as e:
                        logger.error(f"Failed to link Supabase user {uid}: {e}")
                        link_msg = f"⚠️ Could not link account automatically ({e}). Please try again from your Dashboard."
                else:
                    link_msg = f"✅ Telegram registered (Chat ID: {chat_id}) with Medly Companion. Welcome!"
                await send_telegram_reply(chat_id, link_msg)
                return
            else:
                welcome = HELP_TEXT
                if supabase and supabase_initialized:
                    try:
                        linked = supabase.table("users").select("email").eq("telegram_chat_id", str(chat_id)).limit(1).execute()
                        if not linked.data:
                            welcome += "\n🔗 Quick Connect: Send `/link your@email.com` to connect your saved bills & consultations!"
                    except Exception:
                        pass
                await send_telegram_reply(chat_id, welcome)
                return
        elif cmd == "/link":
            if len(parts) < 2 or "@" not in parts[1]:
                await send_telegram_reply(chat_id, "Send your Medly account email like this:\n`/link your@email.com`")
                return
            email_input = parts[1].strip().lower()
            if not supabase or not supabase_initialized:
                await send_telegram_reply(chat_id, "Database is temporarily unavailable. Please try again shortly.")
                return
            try:
                user_match = supabase.table("users").select("id, email").ilike("email", email_input).limit(1).execute()
                if not user_match.data:
                    await send_telegram_reply(
                        chat_id,
                        f"I couldn't find a Medly account for {email_input}. Please sign up on the Medly web app first, then run `/link {email_input}`."
                    )
                    return
                uid = user_match.data[0]["id"]
                supabase.table("users").update({"telegram_chat_id": None}).eq("telegram_chat_id", str(chat_id)).execute()
                supabase.table("users").update({
                    "telegram_chat_id": str(chat_id),
                    "telegram_notifications_enabled": True,
                }).eq("id", uid).execute()
                await send_telegram_reply(
                    chat_id,
                    f"🎉 Linked to {user_match.data[0]['email']}! You can now ask me about your saved pharmacy bills and consultations anytime."
                )
            except Exception as e:
                logger.error(f"Failed to link via email {email_input}: {e}")
                await send_telegram_reply(chat_id, "Could not link that account right now. Please try again.")
            return
        elif cmd == "/help":
            await send_telegram_reply(chat_id, HELP_TEXT)
            return
        elif cmd == "/privacy":
            await send_telegram_reply(chat_id, PRIVACY_TEXT)
            return
        elif cmd == "/timezone":
            tz_res = handle_timezone_command(text)
            await send_telegram_reply(chat_id, tz_res["message"])
            return
        elif cmd == "/clear":
            clear_history(chat_id)
            await send_telegram_reply(chat_id, "Conversation memory cleared.")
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

    # 4. AUTONOMOUS AGENT TURN (Contextual memory, natural conversation & autonomous tools)
    reply_markup = None
    try:
        reply_text = await run_agent_turn(chat_id, text, dispatch_scheduled_reminder, supabase_client=supabase)
    except Exception as e:
        logger.error(f"Error in telegram agent turn: {e}")
        # Graceful fallback to router if agent encounters unexpected API issue
        router_intent = route_user_message(text)
        if router_intent.intent == "reminder" and router_intent.reminder:
            target_utc, conf_msg, _ = resolve_reminder_timing(router_intent.reminder, "Asia/Kolkata")
            reply_text = conf_msg
            if target_utc:
                delay = max(1.0, (target_utc - datetime.now(timezone.utc)).total_seconds())
                asyncio.create_task(dispatch_scheduled_reminder(chat_id, router_intent.reminder.title or "Scheduled Task", delay))
        else:
            reply_text = "I'm here to support you with your health routines, reminders, and symptom tracking. How can I assist you right now?"

    await send_telegram_reply(chat_id, reply_text, reply_markup)

@app.post("/telegram/webhook")
async def telegram_webhook(
    update: dict,
    background_tasks: BackgroundTasks,
    x_telegram_bot_api_secret_token: Optional[str] = Header(None)
):
    """
    Spec v2 Telegram Webhook Ingress Gateway.
    Verifies secret token if configured in environment, acknowledges Telegram immediately with 200 OK,
    and processes message asynchronously in background to prevent webhook connection timeouts.
    """
    if TELEGRAM_WEBHOOK_SECRET:
        if x_telegram_bot_api_secret_token != TELEGRAM_WEBHOOK_SECRET:
            logger.warning("Rejected telegram webhook: invalid secret token")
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
async def api_meds_check(payload: dict):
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
    if not authorization or not authorization.startswith("Bearer "):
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
        logger.warning(f"Auth token verification failed: {err}")
        raise HTTPException(status_code=401, detail="Invalid or expired session")


def _require_user_id(authorization: Optional[str]) -> str:
    user_id, _ = _require_user(authorization)
    return user_id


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
async def scan_pharmacy_bill(
    image: UploadFile = File(...),
    authorization: Optional[str] = Header(None),
):
    """Run OCR + structured JSON extraction on an uploaded pharmacy bill image."""
    user_id = _require_user_id(authorization)

    if image.content_type and image.content_type not in ALLOWED_IMAGE_TYPES:
        raise HTTPException(status_code=400, detail="Only JPEG, PNG, or WebP images are supported")

    raw_bytes = await image.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Empty image uploaded")
    if len(raw_bytes) > MAX_IMAGE_SIZE_BYTES:
        raise HTTPException(status_code=400, detail="Image exceeds 10 MB limit")

    # Resize large phone photos for fast, reliable OCR while keeping original bytes for storage
    ocr_encoded = base64.b64encode(raw_bytes).decode("utf-8")
    try:
        import io
        from PIL import Image, ImageOps
        with Image.open(io.BytesIO(raw_bytes)) as img:
            img = ImageOps.exif_transpose(img).convert("RGB")
            img.thumbnail((1600, 1600))
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=88)
            ocr_encoded = base64.b64encode(buf.getvalue()).decode("utf-8")
    except Exception as img_err:
        logger.debug(f"Using original image bytes for OCR: {img_err}")

    encoded = base64.b64encode(raw_bytes).decode("utf-8")
    parsed = extract_bill_data(ocr_encoded)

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
        logger.warning(f"Storage upload fallback to data URL for {user_id}: {storage_err}")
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
async def list_pharmacy_records(authorization: Optional[str] = Header(None)):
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
    for rec in records:
        rec["preview_url"] = _sign_bill_image(rec.get("image_path"), rec.get("image_data_url"))
    return {"records": records}


@app.post("/api/pharmacy/records")
async def save_pharmacy_record(payload: dict, authorization: Optional[str] = Header(None)):
    """Save user-confirmed medicines, original image reference, and consultation context."""
    user_id, user_email = _require_user(authorization)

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
    existing_user = supabase.table("users").select("id").eq("id", user_id).limit(1).execute()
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

    # If user has Telegram linked and active recurring reminders from an older visit, ask whether to stop them
    try:
        u_res = supabase.table("users").select("telegram_chat_id").eq("id", user_id).limit(1).execute()
        chat_id = u_res.data[0].get("telegram_chat_id") if u_res.data else None
        if chat_id:
            active_rems = (
                supabase.table("reminders")
                .select("id")
                .eq("user_id", user_id)
                .eq("status", "active")
                .eq("kind", "recurring")
                .execute()
            )
            count = len(active_rems.data or [])
            if count > 0:
                prompt_markup = {
                    "inline_keyboard": [[
                        {"text": "Stop Old Reminders 🛑", "callback_data": "rem_stop_all_old"},
                        {"text": "Keep Both Active ✅", "callback_data": "rem_keep_both"},
                    ]]
                }
                await send_telegram_reply(
                    int(chat_id),
                    f"📋 New prescription saved for {symptom}.\n\nYou still have {count} active medication reminder(s) from an earlier prescription. Should I stop those old alerts?",
                    prompt_markup,
                )
    except Exception as notify_err:
        logger.debug(f"Telegram new-bill check-in skipped: {notify_err}")

    return {"record": saved}


@app.delete("/api/pharmacy/records/{record_id}")
async def delete_pharmacy_record(record_id: str, authorization: Optional[str] = Header(None)):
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
    if img_path:
        try:
            supabase.storage.from_("pharmacy-bills").remove([img_path])
        except Exception as err:
            logger.debug(f"Could not delete storage file {img_path}: {err}")

    supabase.table("pharmacy_records").delete().eq("id", record_id).eq("user_id", user_id).execute()
    return {"deleted": True, "id": record_id}


@app.post("/api/pharmacy/search")
async def search_pharmacy_history(payload: dict, authorization: Optional[str] = Header(None)):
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
    for rec in result.get("matches") or []:
        rec["preview_url"] = _sign_bill_image(rec.get("image_path"), rec.get("image_data_url"))
    return result


@app.delete("/api/user/data")
async def erase_user_data(authorization: Optional[str] = Header(None)):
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
