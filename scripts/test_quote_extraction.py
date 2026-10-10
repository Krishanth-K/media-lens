"""
Compare Ollama vs Gemini quote extraction on the same article text.
Run from the project root: python scripts/test_quote_extraction.py
"""

import sys
import json
import requests
import os

sys.path.insert(0, "src")

from neutral_news.extract.constants import ROLE_LABELS
from neutral_news.config import OLLAMA_BASE_URL, OLLAMA_MODEL

# ── Sample article ────────────────────────────────────────────────────────────
ARTICLE = """
Prime Minister Narendra Modi on Friday said that the government was fully committed
to ensuring the welfare of every citizen. "We will leave no stone unturned to bring
prosperity to every household," he declared at a rally in Varanasi.

Opposition leader Rahul Gandhi, however, dismissed the claims as empty promises.
"The government has failed the poor of this country time and again," Gandhi told
reporters in New Delhi. He further stated that unemployment had reached a 45-year
high under the current administration.

Senior economist Dr. Meenakshi Rao from the National Institute of Public Finance
cautioned that while headline growth numbers looked strong, the distributional
impact remained skewed. According to her research, "The bottom 40 percent of
households have seen real income stagnate over the past three years."

A police spokesperson confirmed that three suspects were taken into custody in
connection with the protests that broke out near Parliament earlier this week.
"We are investigating the matter and further arrests cannot be ruled out," the
spokesperson added.

Local shopkeeper Ramesh Gupta expressed frustration: "Prices have gone through the
roof. I can barely make ends meet these days." His sentiment was echoed by several
residents of the neighbourhood who said they were struggling with the rising cost
of essential commodities.

Finance Minister Nirmala Sitharaman defended the government's record, saying that
India remained one of the fastest-growing major economies in the world and that
corrective measures were being taken to address inflation concerns.
"""

ROLE_LABELS_STR = str(ROLE_LABELS)

# ── Ollama raw call ───────────────────────────────────────────────────────────
def call_ollama_raw():
    prompt = f"""You are an expert news analyst. Your task is to extract EVERY direct and indirect quote from the provided article.

Guidelines:
1. Scan the entire text. Do not stop after the first few quotes.
2. Look for direct quotes (inside \" \") and indirect quotes (phrases like 'stated that...', 'according to...', 'claimed that...').
3. For every quote, identify the speaker and their role.
4. Role must be exactly one of: {ROLE_LABELS_STR}, other.

Output Format:
Return a JSON object with a key "quotes" containing a list of all found quotes.
No explanation, no markdown, no code fences.

Example:
{{"quotes": [
    {{"quote_text": "The economy is growing", "speaker": "Minister X", "role": "government"}},
    {{"quote_text": "We disagree with the findings", "speaker": "Opposition Y", "role": "opposition"}}
]}}

Article:
{ARTICLE}"""

    payload = {
        "model": OLLAMA_MODEL,
        "prompt": prompt,
        "stream": False,
        "format": "json",
    }
    resp = requests.post(f"{OLLAMA_BASE_URL}/api/generate", json=payload)
    resp.raise_for_status()
    raw = resp.json().get("response", "")
    return raw

# ── Gemini raw call ───────────────────────────────────────────────────────────
def call_gemini_raw():
    try:
        import google.genai as genai
        from neutral_news.config import GEMINI_API_KEY_POOL
        client = genai.Client(api_key=GEMINI_API_KEY_POOL[0])
        prompt = f"""Extract all direct and indirect quotes from the news article below.
    For each quote, identify the speaker's name and their role.

    Role must be exactly one of: {ROLE_LABELS_STR}, other

    Return ONLY a JSON array. No explanation, no markdown, no code fences.
    Example: [{{"quote_text": "We will act soon", "speaker": "Amit Shah", "role": "government"}}]

    Article:
    {ARTICLE}"""
        response = client.models.generate_content(model="gemini-2.0-flash", contents=prompt)
        return response.text.strip()
    except Exception as e:
        return f"[Gemini error: {e}]"


# ── Main ──────────────────────────────────────────────────────────────────────
def parse_ollama(raw: str):
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            return data.get("quotes", [])
        return data if isinstance(data, list) else []
    except Exception as e:
        return f"[parse error: {e}]  raw={raw[:300]}"


def parse_gemini(raw: str):
    if raw.startswith("```"):
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
        raw = raw.strip()
    try:
        data = json.loads(raw)
        return data if isinstance(data, list) else []
    except Exception as e:
        return f"[parse error: {e}]  raw={raw[:300]}"


def print_quotes(label, quotes):
    print(f"\n{'='*60}")
    print(f"  {label}")
    print(f"{'='*60}")
    if isinstance(quotes, str):
        print(f"  ERROR: {quotes}")
        return
    print(f"  Found {len(quotes)} quotes\n")
    for i, q in enumerate(quotes, 1):
        if not isinstance(q, dict):
            print(f"  [{i}] (invalid entry: {q})")
            continue
        print(f"  [{i}] Speaker : {q.get('speaker', 'N/A')}")
        print(f"       Role    : {q.get('role', 'N/A')}")
        print(f"       Quote   : {q.get('quote_text', 'N/A')[:120]}")
        print()


if __name__ == "__main__":
    print("\n=== QUOTE EXTRACTION COMPARISON ===")
    print(f"Ollama model : {OLLAMA_MODEL}")
    print(f"Ollama URL   : {OLLAMA_BASE_URL}")
    print(f"\nArticle length: {len(ARTICLE)} chars, ~{len(ARTICLE.split())} words")
    print(f"\nExpected quotes in article: ~7")

    # ── Ollama ────────────────────────────────────────────────────────────────
    print("\n[Ollama] Calling model... (may take a few seconds)")
    ollama_raw = call_ollama_raw()
    print(f"\n[Ollama] Raw response ({len(ollama_raw)} chars):")
    print("-" * 60)
    print(ollama_raw[:2000])
    if len(ollama_raw) > 2000:
        print(f"... (truncated, full length={len(ollama_raw)})")
    print("-" * 60)
    ollama_quotes = parse_ollama(ollama_raw)
    print_quotes("OLLAMA QUOTES", ollama_quotes)

    # ── Gemini ────────────────────────────────────────────────────────────────
    print("\n[Gemini] Calling API...")
    gemini_raw = call_gemini_raw()
    print(f"\n[Gemini] Raw response ({len(gemini_raw)} chars):")
    print("-" * 60)
    print(gemini_raw[:2000])
    print("-" * 60)
    gemini_quotes = parse_gemini(gemini_raw)
    print_quotes("GEMINI QUOTES", gemini_quotes)

    # ── Summary ───────────────────────────────────────────────────────────────
    print(f"\n{'='*60}")
    print(f"  SUMMARY")
    print(f"{'='*60}")
    ollama_count = len(ollama_quotes) if isinstance(ollama_quotes, list) else "error"
    gemini_count = len(gemini_quotes) if isinstance(gemini_quotes, list) else "error"
    print(f"  Ollama ({OLLAMA_MODEL}) : {ollama_count} quotes")
    print(f"  Gemini (gemini-2.0-flash)  : {gemini_count} quotes")
