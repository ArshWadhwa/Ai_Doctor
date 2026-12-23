import os
import base64
import logging
import requests
from dotenv import load_dotenv
from time import monotonic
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

# Vision models for OpenRouter
VISION_MODELS = [
    "nvidia/nemotron-3.5-super-vl:free",
    "openrouter/free",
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
            _groq_client = Groq(api_key=current_key, timeout=12, max_retries=0)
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

def analyze_image_with_query(query: str, model: str = None, encoded_image: str = "", *, mime_type: str = "image/jpeg") -> str:
    """
    Analyze image with clinical query using OpenRouter multimodal vision models
    (or Groq if an explicit supported Groq vision model is provided).
    """
    # 1. Try Groq only if an explicit non-decommissioned Groq vision model is passed
    groq_client = get_groq_client()
    if groq_client and model and "llama-3.2-11b-vision" not in model and "llama-4" not in model:
        try:
            messages = [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": query},
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:{mime_type};base64,{encoded_image}"
                            },
                        },
                    ],
                }
            ]
            chat_completion = groq_client.chat.completions.create(
                messages=messages,
                model=model,
                timeout=15.0
            )
            content = chat_completion.choices[0].message.content
            if content and content.strip():
                return clean_medical_text(content)
        except Exception as groq_err:
            logger.warning(f"Groq vision analysis failed, switching to OpenRouter vision fallback...")

    # 2. OpenRouter Vision models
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
                                    "url": f"data:{mime_type};base64,{encoded_image}"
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
                    timeout=(4, 15)
                )
                if response.status_code == 200:
                    result = response.json()
                    if "choices" in result and len(result["choices"]) > 0:
                        content = result["choices"][0]["message"]["content"]
                        if content and content.strip():
                            return clean_medical_text(content)
                logger.warning(f"OpenRouter vision with {v_model} returned {response.status_code}")
            except Exception as e:
                logger.warning(f"Error querying OpenRouter vision model {v_model}")
                continue
    return ""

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
    deadline = monotonic() + 35
    groq_client = get_groq_client()
    if groq_client:
        for groq_model in ["openai/gpt-oss-20b", "qwen/qwen3.8-27b", "openai/gpt-oss-120b"]:
            if monotonic() >= deadline:
                break
            try:
                chat_completion = groq_client.chat.completions.create(
                    messages=[{"role": "user", "content": query}],
                    model=groq_model,
                    timeout=min(12, max(1, deadline - monotonic())),
                    temperature=0.3,
                    max_tokens=1000,
                )
                if chat_completion.choices and len(chat_completion.choices) > 0:
                    content = chat_completion.choices[0].message.content
                    if content and content.strip():
                        return clean_medical_text(content)
            except Exception as e:
                logger.warning(f"Groq text model {groq_model} failed, falling back...")
                if "invalid_api_key" in str(e).lower() or "401" in str(e):
                    global _groq_disabled
                    _groq_disabled = True
                    break

    # 2. Fallback to OpenRouter
    if not OPENROUTER_API_KEY:
        raise RuntimeError("Text provider unavailable")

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
        remaining = deadline - monotonic()
        if remaining < 1:
            break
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
                timeout=(min(4, remaining), min(12, remaining))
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
            logger.warning(f"Model {current_model} call error, trying next fallback...")
            continue

    raise RuntimeError("Text provider unavailable")
