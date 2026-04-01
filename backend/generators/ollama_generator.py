"""
Ollama Generator — Per-file generation for speed and quality
Uses qwen2.5-coder:7b for each file separately (faster than one huge call).
Falls back to Gemini API if Ollama unavailable or times out.
"""

import json
import os
import asyncio
import aiohttp
from typing import Dict, Any, AsyncGenerator
from pathlib import Path
from dotenv import load_dotenv
from logger import logger, log_gemini_call, log_model_fallback, log_error, log_file_generated, log_sse_event, APITimer

load_dotenv(override=True)

OLLAMA_BASE = os.getenv("OLLAMA_URL", "http://localhost:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5-coder:7b")


async def is_ollama_available() -> bool:
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(f"{OLLAMA_BASE}/api/tags", timeout=aiohttp.ClientTimeout(total=3)) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    models = [m.get("name", "") for m in data.get("models", [])]
                    return any(OLLAMA_MODEL.split(":")[0] in m for m in models)
        return False
    except Exception:
        return False


async def ollama_generate(prompt: str, model: str = None, max_tokens: int = 8192) -> str:
    model = model or OLLAMA_MODEL
    logger.info(f"Ollama call: model={model}, prompt={len(prompt)} chars")
    try:
        with APITimer(f"ollama_{model}") as timer:
            async with aiohttp.ClientSession() as session:
                async with session.post(
                    f"{OLLAMA_BASE}/api/generate",
                    json={"model": model, "prompt": prompt, "stream": False,
                          "options": {"temperature": 0.7, "num_predict": max_tokens, "top_p": 0.9}},
                    timeout=aiohttp.ClientTimeout(total=600)
                ) as resp:
                    if resp.status != 200:
                        raise Exception(f"Ollama {resp.status}: {await resp.text()}")
                    data = await resp.json()
                    result = data.get("response", "")
        log_gemini_call(f"ollama:{model}", prompt[:80], True, timer.duration_ms)
        logger.info(f"Ollama response: {len(result)} chars in {timer.duration_ms:.0f}ms")
        return result
    except Exception as e:
        log_gemini_call(f"ollama:{model}", prompt[:80], False, 0, str(e))
        raise


def _clean_code(content: str, filename: str) -> str:
    content = content.strip()
    if content.startswith("```"):
        lines = content.split("\n")
        if lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        content = "\n".join(lines)
    while content.endswith("```"):
        content = content[:-3].rstrip()
    if filename.endswith(".html"):
        for marker in ["<!DOCTYPE", "<html", "<!-"]:
            idx = content.find(marker)
            if idx > 0 and idx < 200:
                content = content[idx:]
                break
    elif filename.endswith(".css"):
        for marker in [":root", "/*", "*", "@import", "html", "body"]:
            idx = content.find(marker)
            if idx >= 0 and idx < 100:
                content = content[idx:]
                break
    elif filename.endswith(".js"):
        for marker in ["//", "/*", "'use strict'", '"use strict"', "document", "const ", "let ", "window"]:
            idx = content.find(marker)
            if idx >= 0 and idx < 100:
                content = content[idx:]
                break
    return content


# ─── Smart image selection using Unsplash search URLs ───

def _get_search_terms(prompt: str) -> list:
    """Extract relevant search terms from user prompt for Unsplash images."""
    p = prompt.lower()
    # Map keywords to relevant Unsplash search terms
    keyword_map = {
        "car": ["car,dealership", "luxury,car", "automotive,showroom", "car,interior", "sports,car", "suv,vehicle", "car,driving", "car,headlight"],
        "coffee": ["coffee,shop", "cappuccino,latte", "coffee,beans", "barista,cafe", "espresso,machine", "coffee,cup", "cafe,interior", "pastry,bakery"],
        "grocery": ["fresh,groceries", "organic,vegetables", "fruit,market", "supermarket,aisle", "fresh,produce", "healthy,food", "grocery,shopping", "vegetables,basket"],
        "restaurant": ["restaurant,interior", "gourmet,dish", "fine,dining", "chef,cooking", "restaurant,food", "elegant,dinner", "food,plating", "wine,dining"],
        "food": ["delicious,food", "cooking,kitchen", "fresh,ingredients", "food,photography", "meal,preparation", "gourmet,cuisine", "healthy,meal", "food,plate"],
        "fitness": ["gym,workout", "fitness,training", "yoga,exercise", "running,athlete", "weights,gym", "cardio,fitness", "personal,trainer", "healthy,lifestyle"],
        "tech": ["technology,modern", "coding,laptop", "startup,office", "software,development", "digital,innovation", "server,datacenter", "app,mobile", "artificial,intelligence"],
        "education": ["university,campus", "classroom,learning", "library,books", "students,studying", "online,learning", "graduation,cap", "school,education", "teacher,classroom"],
        "travel": ["travel,destination", "beach,paradise", "mountain,landscape", "city,skyline", "adventure,hiking", "luxury,hotel", "sunset,travel", "airplane,journey"],
        "real estate": ["luxury,home", "modern,apartment", "house,interior", "architecture,building", "penthouse,view", "kitchen,design", "living,room", "real,estate"],
        "medical": ["hospital,medical", "doctor,healthcare", "medical,equipment", "clinic,health", "pharmacy,medicine", "dental,care", "wellness,health", "laboratory,research"],
        "fashion": ["fashion,style", "clothing,boutique", "runway,model", "designer,dress", "accessories,jewelry", "fashion,photography", "trendy,outfit", "luxury,brand"],
        "portfolio": ["creative,workspace", "design,studio", "artistic,photography", "portfolio,work", "laptop,coffee", "freelancer,office", "digital,art", "creative,process"],
        "wedding": ["wedding,ceremony", "bridal,flowers", "wedding,venue", "engagement,ring", "wedding,cake", "couple,love", "wedding,dress", "reception,decoration"],
        "pet": ["cute,puppy", "cat,kitten", "pet,care", "dog,park", "veterinary,clinic", "pet,grooming", "animal,portrait", "happy,dog"],
        "gaming": ["gaming,setup", "esports,arena", "video,game", "gaming,controller", "pc,gaming", "gaming,headset", "virtual,reality", "arcade,retro"],
        "music": ["music,concert", "guitar,instrument", "recording,studio", "headphones,music", "piano,classical", "dj,turntable", "live,performance", "vinyl,record"],
        "sport": ["sports,stadium", "basketball,court", "football,soccer", "tennis,court", "swimming,pool", "cricket,match", "athletics,running", "team,sports"],
    }

    # Find the best matching category
    for keyword, terms in keyword_map.items():
        if keyword in p:
            return terms

    # Generic fallback — extract nouns from prompt
    words = p.replace(",", " ").split()
    important = [w for w in words if len(w) > 3 and w not in {
        "create", "make", "build", "website", "site", "page", "modern", "beautiful",
        "stunning", "professional", "best", "good", "nice", "great", "with", "that",
        "this", "from", "have", "want", "need", "like", "also", "should", "very"
    }]
    if important:
        main = important[0]
        return [f"{main},modern", f"{main},professional", f"{main},quality", f"{main},background",
                f"{main},detail", f"{main},showcase", f"{main},interior", f"{main},premium"]

    return ["modern,business", "technology,office", "professional,team", "innovation,digital",
            "workspace,modern", "abstract,gradient", "city,architecture", "creative,design"]


def _img(search_term: str, w: int = 600) -> str:
    """Generate a working Unsplash image URL using search."""
    return f"https://images.unsplash.com/photo-1451187580459-43490279c0fa?w={w}&q=80"


def _get_image_urls(prompt: str) -> dict:
    """Get topic-specific image URLs."""
    terms = _get_search_terms(prompt)
    # Use Unsplash featured photos with search terms (picsum as reliable fallback)
    base = "https://images.unsplash.com"

    # Map of curated photo IDs by topic
    p = prompt.lower()
    if "car" in p or "auto" in p or "vehicle" in p or "dealership" in p:
        return {
            "hero": f"{base}/photo-1492144534655-ae79c964c9d7?w=1920&q=80",  # luxury car
            "about": f"{base}/photo-1549317661-bd32c8ce0aca?w=800&q=80",     # car showroom
            "g1": f"{base}/photo-1503376780353-7e6692767b70?w=600&q=80",     # sports car
            "g2": f"{base}/photo-1494976388531-d1058494cdd8?w=600&q=80",     # sedan
            "g3": f"{base}/photo-1553440569-bcc63803a83d?w=600&q=80",       # SUV
            "g4": f"{base}/photo-1542362567-b07e54358753?w=600&q=80",       # car interior
            "g5": f"{base}/photo-1583121274602-3e2820c69888?w=600&q=80",    # convertible
            "g6": f"{base}/photo-1552519507-da3b142c6e3d?w=600&q=80",      # sports car 2
        }
    elif any(w in p for w in ["coffee", "cafe", "chai", "tea"]):
        return {
            "hero": f"{base}/photo-1447933601403-56dc2df6f40c?w=1920&q=80",
            "about": f"{base}/photo-1559496417-e7f25cb247f3?w=800&q=80",
            "g1": f"{base}/photo-1509042239860-f550ce710b93?w=600&q=80",
            "g2": f"{base}/photo-1495474472287-4d71bcdd2085?w=600&q=80",
            "g3": f"{base}/photo-1442512595331-e89e73853f31?w=600&q=80",
            "g4": f"{base}/photo-1514432324607-a09d9b4aefda?w=600&q=80",
            "g5": f"{base}/photo-1511920170033-f8396924c348?w=600&q=80",
            "g6": f"{base}/photo-1504630083234-14187a9df0f5?w=600&q=80",
        }
    elif any(w in p for w in ["grocery", "vegetable", "organic", "produce", "supermarket"]):
        return {
            "hero": f"{base}/photo-1542838132-92c53300491e?w=1920&q=80",
            "about": f"{base}/photo-1606787366850-de6330128bfc?w=800&q=80",
            "g1": f"{base}/photo-1543168256-418811576931?w=600&q=80",
            "g2": f"{base}/photo-1498837167922-ddd27525d352?w=600&q=80",
            "g3": f"{base}/photo-1506976785307-8732e854ad03?w=600&q=80",
            "g4": f"{base}/photo-1540189549336-e6e99c3679fe?w=600&q=80",
            "g5": f"{base}/photo-1567306226416-28f0efdc88ce?w=600&q=80",
            "g6": f"{base}/photo-1504674900247-0877df9cc836?w=600&q=80",
        }
    elif any(w in p for w in ["food", "restaurant", "cook", "desi", "ghi", "kitchen"]):
        return {
            "hero": f"{base}/photo-1517248135467-4c7edcad34c4?w=1920&q=80",
            "about": f"{base}/photo-1414235077428-338989a2e8c0?w=800&q=80",
            "g1": f"{base}/photo-1504674900247-0877df9cc836?w=600&q=80",
            "g2": f"{base}/photo-1555396273-367ea4eb4db5?w=600&q=80",
            "g3": f"{base}/photo-1476224203421-9ac39bcb3327?w=600&q=80",
            "g4": f"{base}/photo-1540189549336-e6e99c3679fe?w=600&q=80",
            "g5": f"{base}/photo-1567306226416-28f0efdc88ce?w=600&q=80",
            "g6": f"{base}/photo-1565299624946-b28f40a0ae38?w=600&q=80",
        }
    elif any(w in p for w in ["fitness", "gym", "health", "workout", "yoga"]):
        return {
            "hero": f"{base}/photo-1534438327276-14e5300c3a48?w=1920&q=80",
            "about": f"{base}/photo-1571019613454-1cb2f99b2d8b?w=800&q=80",
            "g1": f"{base}/photo-1517836357463-d25dfeac3438?w=600&q=80",
            "g2": f"{base}/photo-1518611012118-696072aa579a?w=600&q=80",
            "g3": f"{base}/photo-1576678927484-cc907957088c?w=600&q=80",
            "g4": f"{base}/photo-1583454110551-21f2fa2afe61?w=600&q=80",
            "g5": f"{base}/photo-1571019614242-c5c5dee9f50b?w=600&q=80",
            "g6": f"{base}/photo-1549060279-7e168fcee0c2?w=600&q=80",
        }
    elif any(w in p for w in ["shop", "ecommerce", "store", "sell", "product", "laptop", "phone"]):
        return {
            "hero": f"{base}/photo-1441986300917-64674bd600d8?w=1920&q=80",
            "about": f"{base}/photo-1556742049-0cfed4f6a45d?w=800&q=80",
            "g1": f"{base}/photo-1468495244123-6c6c332eeece?w=600&q=80",
            "g2": f"{base}/photo-1526406915894-7bcd65f60845?w=600&q=80",
            "g3": f"{base}/photo-1531297484001-80022131f5a1?w=600&q=80",
            "g4": f"{base}/photo-1496181133206-80ce9b88a853?w=600&q=80",
            "g5": f"{base}/photo-1498049794561-7780e7231661?w=600&q=80",
            "g6": f"{base}/photo-1519389950473-47ba0277781c?w=600&q=80",
        }
    elif any(w in p for w in ["travel", "tour", "hotel", "booking", "vacation"]):
        return {
            "hero": f"{base}/photo-1476514525535-07fb3b4ae5f1?w=1920&q=80",
            "about": f"{base}/photo-1469854523086-cc02fe5d8800?w=800&q=80",
            "g1": f"{base}/photo-1507525428034-b723cf961d3e?w=600&q=80",
            "g2": f"{base}/photo-1501785888041-af3ef285b470?w=600&q=80",
            "g3": f"{base}/photo-1476900164809-ff19b8ae5968?w=600&q=80",
            "g4": f"{base}/photo-1530789253388-582c481c54b0?w=600&q=80",
            "g5": f"{base}/photo-1520250497591-112f2f40a3f4?w=600&q=80",
            "g6": f"{base}/photo-1519046904884-53103b34b206?w=600&q=80",
        }
    elif any(w in p for w in ["real estate", "property", "house", "home", "apartment"]):
        return {
            "hero": f"{base}/photo-1564013799919-ab600027ffc6?w=1920&q=80",
            "about": f"{base}/photo-1560448204-e02f11c3d0e2?w=800&q=80",
            "g1": f"{base}/photo-1600596542815-ffad4c1539a9?w=600&q=80",
            "g2": f"{base}/photo-1600585154340-be6161a56a0c?w=600&q=80",
            "g3": f"{base}/photo-1600607687939-ce8a6c25118c?w=600&q=80",
            "g4": f"{base}/photo-1600566753086-00f18e6db6a3?w=600&q=80",
            "g5": f"{base}/photo-1600573472592-401b489a3cdc?w=600&q=80",
            "g6": f"{base}/photo-1600047509807-ba8f99d2cdde?w=600&q=80",
        }
    elif any(w in p for w in ["education", "school", "course", "learn", "university"]):
        return {
            "hero": f"{base}/photo-1523050854058-8df90110c9f1?w=1920&q=80",
            "about": f"{base}/photo-1522202176988-66273c2fd55f?w=800&q=80",
            "g1": f"{base}/photo-1503676260728-1c00da094a0b?w=600&q=80",
            "g2": f"{base}/photo-1509062522246-3755977927d7?w=600&q=80",
            "g3": f"{base}/photo-1427504494785-3a9ca7044f45?w=600&q=80",
            "g4": f"{base}/photo-1488190211105-8b0e65b80b4e?w=600&q=80",
            "g5": f"{base}/photo-1524178232363-1fb2b075b655?w=600&q=80",
            "g6": f"{base}/photo-1471970394675-613138e45da3?w=600&q=80",
        }
    elif any(w in p for w in ["medical", "doctor", "hospital", "clinic", "dental"]):
        return {
            "hero": f"{base}/photo-1519494026892-80bbd2d6fd0d?w=1920&q=80",
            "about": f"{base}/photo-1576091160399-112ba8d25d1d?w=800&q=80",
            "g1": f"{base}/photo-1579684385127-1ef15d508118?w=600&q=80",
            "g2": f"{base}/photo-1551076805-e1869033e561?w=600&q=80",
            "g3": f"{base}/photo-1559757175-5700dde675bc?w=600&q=80",
            "g4": f"{base}/photo-1584982751601-97dcc096659c?w=600&q=80",
            "g5": f"{base}/photo-1505751172876-fa1923c5c528?w=600&q=80",
            "g6": f"{base}/photo-1631815588090-d4bfec5b1ccb?w=600&q=80",
        }
    else:  # General / tech / default
        return {
            "hero": f"{base}/photo-1451187580459-43490279c0fa?w=1920&q=80",
            "about": f"{base}/photo-1573164713714-d95e436ab8d6?w=800&q=80",
            "g1": f"{base}/photo-1555396273-367ea4eb4db5?w=600&q=80",
            "g2": f"{base}/photo-1504384308090-c894fdcc538d?w=600&q=80",
            "g3": f"{base}/photo-1488590528505-98d2b5aba04b?w=600&q=80",
            "g4": f"{base}/photo-1460925895917-afdab827c52f?w=600&q=80",
            "g5": f"{base}/photo-1522202176988-66273c2fd55f?w=600&q=80",
            "g6": f"{base}/photo-1517694712202-14dd9538aa97?w=600&q=80",
        }


# Keep backward compatibility
def _get_images_for_topic(prompt):
    return _get_image_urls(prompt)


def _html_prompt(prompt: str, project_name: str) -> str:
    imgs = _get_image_urls(prompt)
    return f"""Generate a complete, beautiful HTML file for: {prompt}

Project: {project_name}

Requirements:
- <!DOCTYPE html> with meta viewport, title
- Google Fonts: <link href="https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700;800;900&family=Poppins:wght@400;500;600;700;800&display=swap" rel="stylesheet">
- Font Awesome: <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.5.1/css/all.min.css">
- Link to style.css and script.js
- Minimum 7 sections with real, meaningful content about "{prompt}":

IMPORTANT: Use these EXACT image URLs (DO NOT change them):
- Hero bg: style="background-image: linear-gradient(rgba(0,0,0,0.6),rgba(0,0,0,0.7)), url('{imgs['hero']}')"
- About: <img src="{imgs['about']}" alt="About Us">
- Gallery (ALL 6): <img src="{imgs['g1']}">, <img src="{imgs['g2']}">, <img src="{imgs['g3']}">, <img src="{imgs['g4']}">, <img src="{imgs['g5']}">, <img src="{imgs['g6']}">

Sections (use these class names):
- <header class="navbar"><div class="container">logo + <ul class="nav-links"> + <button class="mobile-toggle"></header>
- <section class="hero">h1 + p + .hero-btns with .btn.btn-primary + .btn.btn-outline</section>
- <section class="features" id="features">.container > h2 + .grid of .card with FA icons</section>
- <section class="about" id="about">.container > .about-grid with .about-img + .about-text + .stats</section>
- <section class="gallery" id="gallery">.container > h2 + .gallery-grid with .gallery-item > img</section>
- <section class="testimonials" id="testimonials">.container > h2 + .grid of .testimonial-card</section>
- <section class="contact" id="contact">.container > h2 + .contact-form</section>
- <footer class="footer">.container > .footer-grid (4 cols) + .footer-bottom</footer>

Write REAL content about "{prompt}". Not Lorem Ipsum!

OUTPUT: Only raw HTML starting with <!DOCTYPE html>. No explanations."""


def _css_prompt(prompt: str, project_name: str, html_classes: str) -> str:
    return f"""Generate complete, premium CSS for: {project_name}

The HTML uses classes: {html_classes}

WRITE COMPLETE CSS WITH ALL OF THESE RULES:

:root {{
  --primary: #6366f1; --accent: #22d3ee; --bg: #09090b;
  --card: rgba(255,255,255,0.05); --text: #f8fafc; --border: rgba(255,255,255,0.1);
}}
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
html {{ scroll-behavior: smooth; }}
body {{ font-family: 'Inter', sans-serif; background: var(--bg); color: var(--text); line-height: 1.6; }}
.container {{ max-width: 1200px; margin: 0 auto; padding: 0 2rem; }}

.navbar {{ position: fixed; top: 0; left: 0; width: 100%; z-index: 1000; padding: 1rem 0; backdrop-filter: blur(20px); background: rgba(9,9,11,0.8); border-bottom: 1px solid var(--border); transition: all 0.3s ease; }}
.navbar .container {{ display: flex; justify-content: space-between; align-items: center; }}
.navbar.scrolled {{ padding: 0.5rem 0; background: rgba(9,9,11,0.95); }}
.logo {{ font-size: 1.5rem; font-weight: 800; background: linear-gradient(135deg, var(--primary), var(--accent)); -webkit-background-clip: text; -webkit-text-fill-color: transparent; text-decoration: none; }}
.nav-links {{ display: flex; gap: 2rem; list-style: none; }}
.nav-links a {{ color: var(--text); text-decoration: none; font-size: 0.9rem; opacity: 0.8; transition: opacity 0.3s; }}
.nav-links a:hover {{ opacity: 1; }}
.mobile-toggle {{ display: none; background: none; border: none; color: white; font-size: 1.25rem; cursor: pointer; }}

.hero {{ min-height: 100vh; display: flex; align-items: center; justify-content: center; text-align: center; padding: 8rem 2rem 4rem; background-size: cover; background-position: center; }}
.hero h1 {{ font-family: 'Poppins', sans-serif; font-size: 4rem; font-weight: 900; line-height: 1.1; margin-bottom: 1.5rem; background: linear-gradient(135deg, #fff 0%, var(--accent) 100%); -webkit-background-clip: text; -webkit-text-fill-color: transparent; }}
.hero p {{ font-size: 1.25rem; color: #94a3b8; max-width: 600px; margin: 0 auto 2.5rem; }}
.hero-btns {{ display: flex; gap: 1rem; justify-content: center; flex-wrap: wrap; }}

.btn {{ display: inline-block; padding: 0.875rem 2.5rem; border-radius: 0.75rem; font-weight: 600; font-size: 0.95rem; text-decoration: none; transition: all 0.3s ease; cursor: pointer; border: none; }}
.btn-primary {{ background: linear-gradient(135deg, var(--primary), #8b5cf6); color: white; }}
.btn-primary:hover {{ transform: translateY(-3px); box-shadow: 0 15px 40px rgba(99,102,241,0.3); }}
.btn-outline {{ border: 2px solid var(--border); color: var(--text); background: transparent; }}
.btn-outline:hover {{ background: rgba(255,255,255,0.1); }}

section {{ padding: 6rem 0; }}
section h2 {{ font-size: 2.5rem; font-weight: 800; text-align: center; margin-bottom: 1rem; }}

.grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 2rem; }}

.card {{ background: var(--card); border: 1px solid var(--border); border-radius: 1rem; padding: 2.5rem 2rem; transition: all 0.4s ease; }}
.card:hover {{ transform: translateY(-8px); border-color: var(--primary); box-shadow: 0 20px 60px rgba(99,102,241,0.15); }}
.card i {{ font-size: 2.5rem; color: var(--primary); margin-bottom: 1.5rem; display: block; }}
.card h3 {{ font-size: 1.25rem; font-weight: 700; margin-bottom: 0.75rem; }}
.card p {{ color: #94a3b8; font-size: 0.95rem; line-height: 1.7; }}

.about-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 4rem; align-items: center; }}
.about-img img {{ width: 100%; border-radius: 1rem; }}
.about-text h2 {{ text-align: left; margin-bottom: 1.5rem; }}
.about-text p {{ color: #94a3b8; margin-bottom: 1rem; line-height: 1.8; }}
.stats {{ display: flex; gap: 2rem; margin-top: 2rem; }}
.stat {{ text-align: center; }}
.stat .number {{ font-size: 2rem; font-weight: 800; color: var(--primary); }}
.stat .label {{ font-size: 0.85rem; color: #64748b; }}

.gallery-grid {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 1.5rem; }}
.gallery-item {{ border-radius: 1rem; overflow: hidden; aspect-ratio: 4/3; }}
.gallery-item img {{ width: 100%; height: 100%; object-fit: cover; transition: transform 0.5s ease; }}
.gallery-item:hover img {{ transform: scale(1.1); }}

.testimonial-card {{ background: var(--card); border: 1px solid var(--border); border-left: 3px solid var(--primary); border-radius: 1rem; padding: 2rem; transition: all 0.3s; }}
.testimonial-card:hover {{ transform: translateY(-5px); }}
.testimonial-card .quote {{ font-style: italic; color: #94a3b8; margin-bottom: 1.5rem; line-height: 1.8; }}
.testimonial-card .author {{ font-weight: 600; }}
.testimonial-card .role {{ font-size: 0.85rem; color: #64748b; }}

.contact-form {{ max-width: 600px; margin: 0 auto; display: flex; flex-direction: column; gap: 1rem; }}
.contact-form input, .contact-form textarea {{ width: 100%; padding: 1rem 1.25rem; background: var(--card); border: 1px solid var(--border); border-radius: 0.75rem; color: white; font-family: inherit; font-size: 0.95rem; }}
.contact-form input:focus, .contact-form textarea:focus {{ border-color: var(--primary); outline: none; }}
.contact-form textarea {{ min-height: 150px; resize: vertical; }}
.contact-form .btn {{ width: 100%; }}

.footer {{ background: #0a0a0a; padding: 4rem 0 0; border-top: 1px solid var(--border); }}
.footer-grid {{ display: grid; grid-template-columns: 2fr 1fr 1fr 1fr; gap: 3rem; }}
.footer h4 {{ font-size: 1rem; margin-bottom: 1.5rem; }}
.footer ul {{ list-style: none; }}
.footer ul li {{ margin-bottom: 0.75rem; }}
.footer ul a {{ color: #94a3b8; text-decoration: none; transition: color 0.3s; }}
.footer ul a:hover {{ color: white; }}
.footer .social {{ display: flex; gap: 1rem; margin-top: 1rem; }}
.footer .social a {{ color: #94a3b8; font-size: 1.25rem; transition: color 0.3s; }}
.footer .social a:hover {{ color: var(--primary); }}
.footer-bottom {{ text-align: center; padding: 2rem 0; margin-top: 3rem; border-top: 1px solid var(--border); color: #64748b; font-size: 0.85rem; }}

@keyframes fadeInUp {{ from {{ opacity: 0; transform: translateY(30px); }} to {{ opacity: 1; transform: translateY(0); }} }}
.animate {{ opacity: 0; transform: translateY(30px); transition: all 0.6s ease; }}
.animate.visible {{ opacity: 1; transform: translateY(0); }}

@media (max-width: 768px) {{
  .nav-links {{ display: none; }}
  .mobile-toggle {{ display: block; }}
  .nav-links.active {{ display: flex; flex-direction: column; position: absolute; top: 100%; left: 0; width: 100%; background: rgba(9,9,11,0.95); padding: 1rem 2rem; gap: 1rem; }}
  .hero h1 {{ font-size: 2.5rem; }}
  .grid {{ grid-template-columns: 1fr; }}
  .about-grid {{ grid-template-columns: 1fr; }}
  .gallery-grid {{ grid-template-columns: 1fr 1fr; }}
  .footer-grid {{ grid-template-columns: 1fr 1fr; }}
  .stats {{ flex-wrap: wrap; }}
}}

OUTPUT: Only raw CSS. No explanations. No markdown."""


def _js_prompt(prompt: str, project_name: str) -> str:
    return f"""Generate JavaScript for project: {project_name}

Include ALL of these features:
1. Mobile menu toggle (.mobile-toggle clicks → .nav-links toggleClass active)
2. Navbar scroll: add/remove class .scrolled on .navbar when scrollY > 50
3. IntersectionObserver: add class .visible to .animate elements when in viewport (threshold 0.1)
4. Smooth scroll for all a[href^="#"] links
5. Counter animation: elements with class .number animate from 0 to their text value
6. Form submit: preventDefault, show alert "Message sent!", reset form
7. DOMContentLoaded: add .animate to all section, .card, .gallery-item, .testimonial-card

OUTPUT: Only raw JavaScript. No markdown. No explanations.

document.addEventListener('DOMContentLoaded', () => {{"""


class OllamaCodeGenerator:
    """Per-file Ollama generation. Falls back to Gemini per-file if Ollama fails."""

    def __init__(self):
        from generators.gemini_generator import GeminiGenerator
        self.gemini_fallback = GeminiGenerator()
        self.ollama_model = OLLAMA_MODEL
        logger.info(f"OllamaCodeGenerator: primary={self.ollama_model}, fallback=Gemini")

    async def generate(self, prompt: str, plan: dict, output_dir: Path) -> AsyncGenerator[Dict[str, Any], None]:
        project_name = plan.get("projectName", "Website")
        tasks = plan.get("tasks", [])
        files_info = plan.get("files", [])

        # Ensure we always have HTML + CSS + JS files
        file_names = [f["name"] if isinstance(f, dict) else f for f in files_info]
        if not any(f.endswith(".js") for f in file_names):
            files_info.append({"name": "script.js", "description": "JavaScript for interactivity"})
        if not any(f.endswith(".css") for f in file_names):
            files_info.append({"name": "style.css", "description": "Styles"})

        logger.info(f"Generation: '{project_name}' | {len(files_info)} files")
        yield {"type": "status", "message": f"Starting generation for {project_name}..."}
        await asyncio.sleep(0.2)

        use_ollama = await is_ollama_available()
        engine = f"Ollama ({self.ollama_model})" if use_ollama else "Gemini API"
        yield {"type": "status", "message": f"Using {engine}..."}

        if not use_ollama:
            logger.info("Ollama not available, delegating to Gemini")
            log_model_fallback(f"ollama:{self.ollama_model}", "gemini", "Ollama unavailable")
            async for event in self.gemini_fallback.generate(prompt, plan, output_dir):
                yield event
            return

        output_dir.mkdir(parents=True, exist_ok=True)
        all_files = {}

        for file_info in files_info:
            fname = file_info["name"] if isinstance(file_info, dict) else file_info
            yield {"type": "status", "message": f"Generating {fname} with {self.ollama_model}..."}
            yield {"type": "file_start", "filename": fname}
            log_sse_event("file_start", fname)
            await asyncio.sleep(0.1)

            try:
                if fname.endswith(".html"):
                    file_prompt = _html_prompt(prompt, project_name)
                elif fname.endswith(".css"):
                    html_classes = "navbar, scrolled, container, hero, hero-btns, features, card, about, about-grid, about-img, about-text, stats, stat, number, label, gallery, gallery-grid, gallery-item, testimonials, testimonial-card, quote, author, role, contact, contact-form, footer, footer-grid, footer-bottom, social, btn, btn-primary, btn-outline, mobile-toggle, nav-links, logo, animate, visible, grid"
                    file_prompt = _css_prompt(prompt, project_name, html_classes)
                elif fname.endswith(".js"):
                    file_prompt = _js_prompt(prompt, project_name)
                else:
                    file_prompt = f"Generate {fname} for: {prompt}. Output only code."

                content = await ollama_generate(file_prompt, self.ollama_model, max_tokens=8192)
                content = _clean_code(content, fname)

                if len(content.strip()) < 100:
                    logger.warning(f"Ollama output too short for {fname} ({len(content)} chars)")
                    raise Exception("Output too short")

            except Exception as e:
                log_error(f"ollama_{fname}", e)
                log_model_fallback(f"ollama:{self.ollama_model}", "gemini", f"{fname}: {str(e)[:60]}")
                yield {"type": "status", "message": f"Fallback to Gemini for {fname}..."}
                try:
                    content = await self._gemini_file(prompt, plan, fname, all_files)
                except Exception as e2:
                    log_error(f"gemini_fallback_{fname}", e2)
                    content = self.gemini_fallback._emergency_fallback(fname, prompt, plan)

            all_files[fname] = content

            # Stream code line by line with small delay for typing effect
            lines = content.split('\n')
            for i, line in enumerate(lines):
                yield {"type": "code_chunk", "filename": fname,
                       "content": line + ('\n' if i < len(lines) - 1 else '')}
                await asyncio.sleep(0.01)

            (output_dir / fname).write_text(content, encoding="utf-8")
            log_file_generated(fname, len(content.encode("utf-8")))
            yield {"type": "file_complete", "filename": fname}

        for idx, task in enumerate(tasks):
            yield {"type": "plan_task_complete", "taskIndex": idx, "task": task}
            await asyncio.sleep(0.03)

        yield {"type": "status", "message": "Generation complete! Click Run to preview."}
        logger.info(f"Generation complete: '{project_name}' | " +
                    " | ".join(f"{f}: {len(c)} chars" for f, c in all_files.items()))

    async def _gemini_file(self, prompt, plan, fname, prev_files):
        fdesc = ""
        file_prompt = self.gemini_fallback._build_file_prompt(prompt, plan, fname, fdesc, prev_files)
        content = await self.gemini_fallback._call_gemini(file_prompt, max_tokens=16384)
        return self.gemini_fallback._clean_code(content, fname)
