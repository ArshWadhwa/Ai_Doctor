"""
AI Health Companion - Rule-Based Red Flag Gate
Section 6.1 of Design Spec v2.

Deterministic, zero-LLM regex/rule gate for acute clinical red flags.
Supports English, Hindi, and Hinglish transliterations.
Bias toward false positives: A false positive is a brief annoyance; a false negative is dangerous.
"""

import re
from dataclasses import dataclass
from typing import Optional, List, Dict

@dataclass
class RedFlagRule:
    category: str
    pattern: re.Pattern
    description: str

@dataclass
class RedFlagMatch:
    category: str
    matched_phrase: str
    emergency_message: str
    is_self_harm: bool = False

# Emergency messages - Verified official numbers for India
STANDARD_EMERGENCY_MESSAGE = (
    "⚠️ This could be serious. Please call 112 now or go to the nearest emergency room. "
    "If you can, don't be alone."
)

SELF_HARM_EMERGENCY_MESSAGE = (
    "You are not alone, and support is available right now. Please reach out immediately:\n"
    "• Tele-MANAS (24/7 Free Helpline): 14416 or 1800-89-14416\n"
    "• Emergency Services: 112\n"
    "Please reach out to a trusted family member, friend, or healthcare professional right now."
)

def get_emergency_message(category: str) -> str:
    """Return appropriate fixed emergency reply based on category"""
    if category == "self_harm":
        return SELF_HARM_EMERGENCY_MESSAGE
    return STANDARD_EMERGENCY_MESSAGE

# Compile all regex patterns with IGNORECASE and MULTILINE
_RULES: List[RedFlagRule] = [
    # 1. Cardiac
    RedFlagRule(
        category="cardiac",
        pattern=re.compile(
            r"\b("
            r"chest\s*(is\s*)?(pain|pressure|tight|tightness|heaviness|discomfort|crushing)|"
            r"(pain|pressure)\s*(in|around)\s*my\s*chest|"
            r"heart\s*attack|"
            r"cardiac\s*arrest|"
            r"(left\s*arm|shoulder|jaw)\s*(pain|numb|numbness)|"
            r"(pain|numbness)\s*radiating\s*to\s*(my\s*)?(left\s*arm|jaw)|"
            # Hindi / Hinglish
            r"seen[ae]\s*m[eai]+n\s*(dard|dabav|jalan|takleef)|"
            r"chhati\s*m[eai]+n\s*(dard|dabav|jalan|bhari)|"
            r"seena\s*dab\s*raha|"
            r"heart\s*attack\s*(aa\s*raha|aaya|lag\s*raha)|"
            r"(ulta|left)\s*(haath|arm)\s*sunn"
            r")\b",
            re.IGNORECASE
        ),
        description="Acute cardiac symptoms"
    ),

    # 2. Breathing / Respiratory Distress
    RedFlagRule(
        category="breathing",
        pattern=re.compile(
            r"\b("
            r"can['’]?t\s*breathe|"
            r"cannot\s*breathe|"
            r"struggling\s*to\s*breathe|"
            r"hard\s*to\s*breathe|"
            r"gasping\s*for\s*(air|breath)|"
            r"shortness\s*of\s*breath|"
            r"lips\s*turning\s*blue|"
            r"fingertips\s*turning\s*blue|"
            r"suffocating|"
            r"choking|"
            # Hindi / Hinglish
            r"saans\s*nah[ie]+\s*(aa\s*rahi|le\s*pa\s*raha|aarahi)|"
            r"saans\s*lene\s*m[eai]+n\s*(takleef|dikkat|dard)|"
            r"dam\s*ghut\s*raha|"
            r"saans\s*phool\s*rahi|"
            r"saans\s*atak\s*rahi|"
            r"hawa\s*nah[ie]+\s*mil\s*rahi"
            r")\b",
            re.IGNORECASE
        ),
        description="Acute breathing compromise"
    ),

    # 3. Stroke / Neurological Emergency (FAST symptoms)
    RedFlagRule(
        category="stroke",
        pattern=re.compile(
            r"\b("
            r"face\s*(drooping|droop|drooped|dropped)|"
            r"slurred\s*speech|"
            r"can['’]?t\s*(speak|talk)\s*suddenly|"
            r"(sudden\s*)?(weakness|numbness|paralysis)\s*(on\s*(one|right|left)\s*side|in\s*arm|in\s*leg)|"
            r"one\s*sided\s*(weakness|paralysis)|"
            r"loss\s*of\s*speech|"
            r"having\s*a\s*stroke|"
            r"sudden\s*vision\s*loss|"
            # Hindi / Hinglish
            r"muh\s*tedha\s*(ho\s*gaya|pad\s*gaya)|"
            r"chehra\s*tedha|"
            r"bol\s*nah[ie]+\s*pa\s*raha|"
            r"aawaz\s*ladkhada\s*rahi|"
            r"ek\s*taraf\s*ka\s*sharir\s*(sunn|kamzor)|"
            r"adhrang|"
            r"laqwa|"
            r"falij"
            r")\b",
            re.IGNORECASE
        ),
        description="Acute stroke or focal neurological deficit"
    ),

    # 4. Severe Allergy / Anaphylaxis
    RedFlagRule(
        category="severe_allergy",
        pattern=re.compile(
            r"\b("
            r"throat\s*(is\s*)?(swelling|closing|closed|tightening)|"
            r"tongue\s*(is\s*)?(swelling|swollen)|"
            r"swelling\s*after\s*(taking\s*)?(medicine|tablet|pill|injection)|"
            r"anaphylaxis|"
            r"severe\s*allergic\s*reaction|"
            # Hindi / Hinglish
            r"gala\s*(soojh|soojan|band\s*ho)|"
            r"jeebh\s*soojh\s*gayi|"
            r"dawa\s*(lene|khate)?\s*(hi|ke\s*baad)?\s*.*(soojan|swelling|allergy)"
            r")\b",
            re.IGNORECASE
        ),
        description="Anaphylaxis or acute airway angioedema"
    ),

    # 5. Overdose / Poisoning
    RedFlagRule(
        category="overdose",
        pattern=re.compile(
            r"\b("
            r"(accidental|intentional)?\s*overdose|"
            r"took\s*(too\s*many|a\s*lot\s*of|(a\s*)?whole\s*bottle\s*(of\s*)?|all\s*the)\s*(pills|tablets|medication|capsules)|"
            r"swallowed\s*(poison|battery|chemical|cleaning\s*product|acid)|"
            r"drank\s*(poison|chemical|phenyl|bleach)|"
            # Hindi / Hinglish
            r"bahut\s*saari\s*goliya[n]?\s*kha\s*li|"
            r"zeher\s*(kha\s*liya|pee\s*liya)|"
            r"dawa\s*zyada\s*kha\s*li|"
            r"poison\s*kha\s*liya"
            r")\b",
            re.IGNORECASE
        ),
        description="Acute toxicity or drug overdose"
    ),

    # 6. Self-Harm / Crisis
    RedFlagRule(
        category="self_harm",
        pattern=re.compile(
            r"\b("
            r"want\s*to\s*(kill\s*myself|die|end\s*my\s*life)|"
            r"commit\s*suicide|"
            r"thinking\s*of\s*suicide|"
            r"suicidal\s*(thoughts|feelings)?|"
            r"take\s*my\s*own\s*life|"
            r"better\s*off\s*dead|"
            r"going\s*to\s*(kill|hang)\s*myself|"
            # Hindi / Hinglish
            r"khudkushi\s*(karna|karne)|"
            r"jaan\s*den[ae]\s*ka\s*man|"
            r"marne\s*ka\s*man\s*kar\s*raha|"
            r"apne\s*aap\s*ko\s*khatam\s*karna"
            r")\b",
            re.IGNORECASE
        ),
        description="Active crisis or self-harm risk"
    ),

    # 7. Severe Bleeding / Unresponsiveness
    RedFlagRule(
        category="bleeding_unconscious",
        pattern=re.compile(
            r"\b("
            r"(heavy|severe|uncontrolled)\s*bleeding|"
            r"blood\s*(gushing|spurting)|"
            r"(can['’]?t|cannot)\s*stop\s*(the\s*)?bleeding|"
            r"coughing\s*up\s*blood|"
            r"vomiting\s*blood|"
            r"fainted|"
            r"unresponsive|"
            r"passed\s*out|"
            r"loss\s*of\s*consciousness|"
            r"unconscious|"
            # Hindi / Hinglish
            r"khoon\s*(beh|ruk\s*nah[ie]+)\s*raha|"
            r"behosh\s*(ho\s*gaya|hai)|"
            r"chakkar\s*kha\s*ke\s*gir\s*gaya|"
            r"khoon\s*ki\s*ulti"
            r")\b",
            re.IGNORECASE
        ),
        description="Severe hemorrhage or altered consciousness"
    ),
]

def check_red_flags(text: str) -> Optional[RedFlagMatch]:
    """
    Check input text against deterministic red-flag rules.
    Runs FIRST on every user input (text or transcribed voice).
    
    Returns:
        RedFlagMatch if a rule triggers, or None if safe to proceed.
    """
    if not text or not isinstance(text, str):
        return None

    cleaned_text = text.strip()
    if not cleaned_text:
        return None

    for rule in _RULES:
        match = rule.pattern.search(cleaned_text)
        if match:
            matched_phrase = match.group(0)
            is_self_harm = (rule.category == "self_harm")
            return RedFlagMatch(
                category=rule.category,
                matched_phrase=matched_phrase,
                emergency_message=get_emergency_message(rule.category),
                is_self_harm=is_self_harm
            )

    return None
