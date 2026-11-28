import os
import base64
import logging
import requests
from dotenv import load_dotenv
from functools import lru_cache
from groq import Groq

load_dotenv()

logger = logging.getLogger(__name__)

GROQ_API_KEY = os.getenv("GROQ_API_KEY")
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")

# Primary and fallback models for text consultations
TEXT_MODELS = [
    "openrouter/free",
    "nvidia/nemotron-3.5-lightning:free",
    "google/gemma-4-26b-a4b-it:free",
    "liquid/lfm-3-1.7b:free"
]

# Vision models for OpenRouter fallback
VISION_MODELS = [
    "openrouter/free",
    "nvidia/nemotron-3.5-super-vl:free",
    "inclusionai/ling-3.2-flash:free"
]

_groq_client = None
_groq_disabled = False

def get_groq_client():
    """Get or create a singleton Groq client"""
    global _groq_client, _groq_disabled
    current_key = os.getenv("GROQ_API_KEY")
    if not current_key or current_key.startswith("your_"):
        return None
    if _groq_disabled:
        return None
    if _groq_client is None:
        try:
            _groq_client = Groq(api_key=current_key)
        except Exception as e:
            logger.warning(f"Could not initialize Groq client: {e}")
            _groq_client = None
    return _groq_client

def reset_groq_client(new_key: str = None):
    """Reset Groq client state when a new API key is provided"""
    global _groq_client, _groq_disabled
    _groq_disabled = False
    _groq_client = None
    if new_key:
        os.environ["GROQ_API_KEY"] = new_key

def encode_image(image_path: str) -> str:
    """Encode local image file to base64 string"""
    with open(image_path, "rb") as image_file:
        return base64.b64encode(image_file.read()).decode("utf-8")

def analyze_image_with_query(query: str, model: str = None, encoded_image: str = "") -> str:
    """
    Analyze image with clinical query.
    Attempts Groq first (if available), then falls back to OpenRouter multimodal models.
    """
    # 1. Try Groq if client is available
    groq_client = get_groq_client()
    if groq_client:
        try:
            # Use Groq's supported vision model or specified model
            groq_model = "llama-3.2-11b-vision-preview" if not model or "llama-4" in model else model
            messages = [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": query},
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:image/jpeg;base64,{encoded_image}"
                            },
                        },
                    ],
                }
            ]
            chat_completion = groq_client.chat.completions.create(
                messages=messages,
                model=groq_model,
                timeout=25.0
            )
            content = chat_completion.choices[0].message.content
            if content and content.strip():
                return clean_medical_text(content)
        except Exception as groq_err:
            logger.warning(f"Groq vision analysis failed ({groq_err}), switching to OpenRouter vision fallback...")

    # 2. Fallback to OpenRouter Vision models
    if OPENROUTER_API_KEY:
        headers = {
            "Authorization": f"Bearer {OPENROUTER_API_KEY}",
            "Content-Type": "application/json"
        }
        for v_model in VISION_MODELS:
            payload = {
                "model": v_model,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": query},
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": f"data:image/jpeg;base64,{encoded_image}"
                                }
                            }
                        ]
                    }
                ]
            }
            try:
                response = requests.post(
                    "https://openrouter.ai/api/v1/chat/completions",
                    headers=headers,
                    json=payload,
                    timeout=25
                )
                if response.status_code == 200:
                    result = response.json()
                    if "choices" in result and len(result["choices"]) > 0:
                        content = result["choices"][0]["message"]["content"]
                        if content and content.strip():
                            return clean_medical_text(content)
                logger.warning(f"OpenRouter vision with {v_model} returned {response.status_code}: {response.text[:100]}")
            except Exception as e:
                logger.warning(f"Error querying OpenRouter vision model {v_model}: {e}")
                continue

def clean_medical_text(text: str) -> str:
    """Remove all asterisks (* or **) and markdown bold markers from text"""
    if not text:
        return ""
    return text.replace("**", "").replace("*", "").strip()

def analyze_text_only(query: str, model: str = None) -> str:
    """
    Analyze text-only medical consultation using Groq first for sub-second responses,
    with automatic fallback across free OpenRouter models.
    """
    # 1. Try Groq first for high-speed, reliable clinical completion
    groq_client = get_groq_client()
    if groq_client:
        for groq_model in ["openai/gpt-oss-20b", "qwen/qwen3.8-27b", "openai/gpt-oss-120b"]:
            try:
                chat_completion = groq_client.chat.completions.create(
                    messages=[{"role": "user", "content": query}],
                    model=groq_model,
                    temperature=0.3,
                    max_tokens=1000,
                )
                if chat_completion.choices and len(chat_completion.choices) > 0:
                    content = chat_completion.choices[0].message.content
                    if content and content.strip():
                        return clean_medical_text(content)
            except Exception as e:
                logger.warning(f"Groq text model {groq_model} failed: {e}, falling back...")
                if "invalid_api_key" in str(e).lower() or "401" in str(e):
                    global _groq_disabled
                    _groq_disabled = True
                    break

    # 2. Fallback to OpenRouter
    if not OPENROUTER_API_KEY:
        return "Clinical service temporarily unavailable. Please verify API credentials in backend/.env."

    headers = {
        "Authorization": f"Bearer {OPENROUTER_API_KEY}",
        "Content-Type": "application/json"
    }

    # Model priority list: custom model (if supplied and not broken) followed by our resilient free models
    models_to_try = []
    if model and "llama-4-scout" not in model and "glm-4.5" not in model:
        models_to_try.append(model)
    for m in TEXT_MODELS:
        if m not in models_to_try:
            models_to_try.append(m)

    for current_model in models_to_try:
        payload = {
            "model": current_model,
            "messages": [
                {
                    "role": "user",
                    "content": query
                }
            ]
        }
        try:
            response = requests.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers=headers,
                json=payload,
                timeout=25
            )
            if response.status_code == 200:
                result = response.json()
                if "choices" in result and len(result["choices"]) > 0:
                    analysis = result["choices"][0]["message"]["content"]
                    if analysis and analysis.strip():
                        return clean_medical_text(analysis)
            else:
                logger.warning(f"Model {current_model} returned status {response.status_code}, trying next model...")
        except Exception as e:
            logger.warning(f"Model {current_model} call error: {e}, trying next fallback...")
            continue

    return "Unable to generate consultation analysis at this moment. Please try again shortly."