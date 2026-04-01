"""
Gemini Code Generator Module
Premium website generation using Google Gemini API.
Per-file generation for reliability. Includes real Unsplash images.
Auto-degrades model on rate limits.
"""

import json
import os
import asyncio
import google.generativeai as genai
from pathlib import Path
from typing import AsyncGenerator, Dict, Any
from dotenv import load_dotenv
from logger import (
    logger, log_gemini_call, log_model_fallback, log_error,
    log_file_generated, log_sse_event, APITimer
)

load_dotenv(override=True)


class GeminiGenerator:
    """Premium code generator using Gemini. Per-file generation for quality."""

    def __init__(self):
        api_key = os.getenv("GEMINI_API_KEY", "")
        if api_key and api_key != "your_gemini_api_key_here":
            genai.configure(api_key=api_key)
            logger.info("GeminiGenerator initialized with API key")
        else:
            logger.warning("GeminiGenerator: No valid API key!")

        chain = os.getenv("GEMINI_MODEL_CHAIN", "gemini-2.5-flash,gemini-3.1-flash-lite")
        self.model_chain = [m.strip() for m in chain.split(",")]
        self.current_model_index = 0
        logger.info(f"GeminiGenerator model chain: {self.model_chain}")

    def _get_model(self) -> str:
        return self.model_chain[min(self.current_model_index, len(self.model_chain) - 1)]

    def _try_next_model(self, reason: str):
        old = self._get_model()
        if self.current_model_index < len(self.model_chain) - 1:
            self.current_model_index += 1
            log_model_fallback(old, self._get_model(), reason)

    async def _call_gemini(self, prompt: str, max_tokens: int = 8192) -> str:
        """Call Gemini with automatic model fallback on rate limits."""
        while self.current_model_index < len(self.model_chain):
            model_name = self._get_model()
            try:
                with APITimer(f"gemini_{model_name}") as timer:
                    model = genai.GenerativeModel(model_name)
                    response = model.generate_content(
                        prompt,
                        generation_config=genai.GenerationConfig(
                            temperature=0.8,
                            max_output_tokens=max_tokens,
                        )
                    )
                log_gemini_call(model_name, prompt[:80], True, timer.duration_ms)
                text = response.text.strip()
                # Strip markdown fences
                if text.startswith("```"):
                    lines = text.split("\n")
                    if lines[0].startswith("```"):
                        lines = lines[1:]
                    if lines and lines[-1].strip() == "```":
                        lines = lines[:-1]
                    text = "\n".join(lines)
                return text
            except Exception as e:
                es = str(e).lower()
                log_gemini_call(model_name, prompt[:80], False, 0, str(e))
                if any(k in es for k in ["429", "rate limit", "quota", "resource exhausted", "503", "overloaded"]):
                    self._try_next_model(str(e)[:80])
                    continue
                raise
        raise Exception("All models exhausted")

    async def generate(self, prompt: str, plan: dict, output_dir: Path) -> AsyncGenerator[Dict[str, Any], None]:
        """Generate website files. Per-file generation for quality."""
        files_info = plan.get("files", [])
        tasks = plan.get("tasks", [])
        project_name = plan.get("projectName", "Website")

        logger.info(f"Premium generation: '{project_name}' | {len(files_info)} files")
        yield {"type": "status", "message": f"Starting premium generation for {project_name}..."}
        await asyncio.sleep(0.3)

        # Generate files one by one for much better quality
        all_files = {}
        prev_files = {}  # Context for subsequent files

        for file_info in files_info:
            fname = file_info["name"] if isinstance(file_info, dict) else file_info
            fdesc = file_info.get("description", "") if isinstance(file_info, dict) else ""

            yield {"type": "status", "message": f"Crafting {fname}..."}
            yield {"type": "file_start", "filename": fname}
            log_sse_event("file_start", fname)
            await asyncio.sleep(0.2)

            # Build context-aware prompt
            file_prompt = self._build_file_prompt(prompt, plan, fname, fdesc, prev_files)
            
            try:
                content = await self._call_gemini(file_prompt, max_tokens=16384)
                # If the model still gave fences or explanation, clean it
                content = self._clean_code(content, fname)
            except Exception as e:
                log_error(f"generate_{fname}", e)
                content = self._emergency_fallback(fname, prompt, plan)

            all_files[fname] = content
            prev_files[fname] = content

            # Stream with typing effect
            lines = content.split('\n')
            for i, line in enumerate(lines):
                yield {
                    "type": "code_chunk",
                    "filename": fname,
                    "content": line + ('\n' if i < len(lines) - 1 else '')
                }
                await asyncio.sleep(0.012)

            # Save
            output_dir.mkdir(parents=True, exist_ok=True)
            (output_dir / fname).write_text(content, encoding="utf-8")
            log_file_generated(fname, len(content.encode("utf-8")))

            yield {"type": "file_complete", "filename": fname}

        # Complete plan tasks
        for idx, task in enumerate(tasks):
            yield {"type": "plan_task_complete", "taskIndex": idx, "task": task}
            await asyncio.sleep(0.05)

        yield {"type": "status", "message": "Generation complete! Click Run to preview."}
        logger.info(f"Generation complete: '{project_name}'")

    def _build_file_prompt(self, prompt: str, plan: dict, filename: str, description: str, prev_files: dict) -> str:
        """Build a highly specific prompt for each file type."""
        tasks = "\n".join([f"  - {t}" for t in plan.get("tasks", [])])

        # Context from already-generated files
        context = ""
        if prev_files:
            for pname, pcontent in prev_files.items():
                if filename.endswith(".css") and pname.endswith(".html"):
                    context += f"\n--- HTML structure ({pname}) for reference ---\n{pcontent}\n"
                elif filename.endswith(".js") and pname.endswith(".html"):
                    context += f"\n--- HTML ({pname}) for reference ---\n{pcontent}\n"

        if filename.endswith(".html"):
            from generators.ollama_generator import _get_images_for_topic
            imgs = _get_images_for_topic(prompt)
            u = "https://images.unsplash.com"
            return f"""Generate a COMPLETE, SELF-CONTAINED, PRODUCTION-QUALITY HTML file. ALL CSS must be inside a <style> tag. ALL JavaScript must be inside a <script> tag. Do NOT use external style.css or script.js files.

USER REQUEST: {prompt}
PROJECT: {plan.get('projectName', 'Website')}

The output MUST be a single HTML file with:
1. <!DOCTYPE html> and full <head> with Google Fonts (Inter + Poppins) and Font Awesome 6.5.1 CDN
2. A complete <style> tag with ALL CSS (dark theme, :root variables, fixed navbar with .scrolled class, hero full-height, cards, gallery, footer, responsive media queries, animations)
3. These HTML sections IN ORDER:
   a) NAVBAR: fixed, glass effect, logo with gradient text, menu links, mobile hamburger
   b) HERO: full-height, background image url('{u}/{imgs['hero']}?w=1920&q=80') with dark overlay, large heading (4rem+), subtitle, 2 CTA buttons
   c) FEATURES: 3-4 cards in grid, each with <i class="fas fa-..."> icon, title, description
   d) ABOUT: two-column (image + text), image from {u}/{imgs['about']}?w=800&q=80, paragraphs, stats
   e) GALLERY: grid of 6 images with hover overlay:
      {u}/{imgs['g1']}?w=600&q=80, {u}/{imgs['g2']}?w=600&q=80,
      {u}/{imgs['g3']}?w=600&q=80, {u}/{imgs['g4']}?w=600&q=80,
      {u}/{imgs['g5']}?w=600&q=80, {u}/{imgs['g6']}?w=600&q=80
   f) TESTIMONIALS: 3 cards with quote, name, role
   g) CONTACT: form (name, email, message, submit button)
   h) FOOTER: multi-column, logo, quick links, contact info, social icons, copyright
4. A <script> tag at end with: IntersectionObserver, navbar scroll, mobile menu, smooth scroll, counter animation, form handler

Write REAL content related to "{prompt}". No Lorem Ipsum.
OUTPUT: Only the raw HTML starting with <!DOCTYPE html>. No explanations. No markdown."""

        elif filename.endswith(".css"):
            return f"""You are an ELITE CSS developer. Create STUNNING, premium CSS.

USER REQUEST: {prompt}
{context}

TASK: Generate complete CSS for {filename} that makes this website look INCREDIBLY PREMIUM.

REQUIRED CSS FEATURES:
1. CSS Custom Properties for theming (--primary, --accent, --bg, etc.)
2. Smooth transitions on ALL interactive elements (0.3s ease)
3. Hover effects: scale, color shift, shadow elevation
4. Responsive: mobile-first with breakpoints at 768px and 1024px
5. Modern layout: CSS Grid + Flexbox
6. Typography: Inter/Poppins font stack, proper hierarchy
7. Gradient backgrounds (linear-gradient or radial-gradient)
8. Box shadows for cards and elevated elements
9. Backdrop-filter: blur() for glass effects
10. Scroll animations with @keyframes (fadeIn, slideUp, scaleIn)
11. Smooth scrollbar styling
12. Button styles with gradients + hover effects
13. Card components with hover lift effect
14. Proper spacing rhythm (8px base unit)

COLOR SCHEME (choose based on project type):
- Tech/SaaS: #0a0a0a bg, #6366f1 primary, #8b5cf6 accent, #22d3ee highlight
- Restaurant/Food: #1a0a00 bg, #f59e0b primary, #ef4444 accent
- Portfolio: #0f172a bg, #3b82f6 primary, #10b981 accent
- General: #09090b bg, #7c3aed primary, #06b6d4 accent

OUTPUT: Only raw CSS code. No explanations. No markdown fences."""

        elif filename.endswith(".js"):
            return f"""You are an expert JavaScript developer.

USER REQUEST: {prompt}
{context}

TASK: Generate complete JavaScript for {filename}.

INCLUDE THESE FEATURES:
1. Smooth scroll-triggered animations (IntersectionObserver)
2. Mobile hamburger menu toggle
3. Navbar background change on scroll
4. Smooth scrolling for anchor links
5. Any interactive features the project needs
6. Form validation if forms exist
7. Counter animations for stats sections
8. Typing effect or text animations where appropriate
9. Lazy loading for images
10. DOM ready wrapper

Code style: Modern ES6+, clean, well-commented.

OUTPUT: Only raw JavaScript code. No explanations. No markdown fences."""

        else:
            return f"""Generate the complete content for {filename}.
User request: {prompt}
{description}
Output only the raw code/content. No explanations."""

    def _clean_code(self, content: str, filename: str) -> str:
        """Remove any remaining markdown or wrapper text from generated code."""
        content = content.strip()
        # Remove any leading text before the actual code
        if filename.endswith(".html"):
            idx = content.find("<!DOCTYPE") 
            if idx == -1:
                idx = content.find("<html")
            if idx == -1:
                idx = content.find("<!")
            if idx > 0:
                content = content[idx:]
        elif filename.endswith(".css"):
            # Remove everything before first real CSS
            for start in [":root", "*", "/*", "html", "body", "@import", "@font-face"]:
                idx = content.find(start)
                if idx >= 0 and idx < 50:
                    content = content[idx:]
                    break
        elif filename.endswith(".js"):
            for start in ["//", "/*", "'use strict'", '"use strict"', "document", "const ", "let ", "var ", "function", "window", "class "]:
                idx = content.find(start)
                if idx >= 0 and idx < 50:
                    content = content[idx:]
                    break
        return content

    def _emergency_fallback(self, filename: str, prompt: str, plan: dict) -> str:
        """Last resort fallback content."""
        pname = plan.get("projectName", prompt[:50])
        logger.warning(f"Using emergency fallback for {filename}")
        if filename.endswith(".html"):
            return f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{pname}</title>
    <link href="https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700;800&display=swap" rel="stylesheet">
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.5.1/css/all.min.css">
    <link rel="stylesheet" href="style.css">
</head>
<body>
    <header><nav><div class="logo">{pname}</div></nav></header>
    <main>
        <section class="hero">
            <h1>{pname}</h1>
            <p>An amazing website built with Split AI</p>
            <a href="#features" class="btn">Explore</a>
        </section>
        <section id="features" class="features">
            <h2>Features</h2>
            <div class="grid">
                <div class="card"><i class="fas fa-star"></i><h3>Quality</h3><p>Premium quality in every detail</p></div>
                <div class="card"><i class="fas fa-bolt"></i><h3>Speed</h3><p>Lightning fast performance</p></div>
                <div class="card"><i class="fas fa-heart"></i><h3>Design</h3><p>Beautiful modern design</p></div>
            </div>
        </section>
    </main>
    <footer><p>&copy; 2024 {pname}. Built with Split AI.</p></footer>
    <script src="script.js"></script>
</body>
</html>"""
        elif filename.endswith(".css"):
            return """:root { --primary: #6366f1; --bg: #09090b; --text: #f8fafc; --card: #18181b; }
* { margin: 0; padding: 0; box-sizing: border-box; }
html { scroll-behavior: smooth; }
body { font-family: 'Inter', sans-serif; background: var(--bg); color: var(--text); }
.hero { min-height: 100vh; display: flex; flex-direction: column; align-items: center; justify-content: center; text-align: center; padding: 2rem; }
.hero h1 { font-size: 4rem; font-weight: 800; background: linear-gradient(135deg, var(--primary), #22d3ee); -webkit-background-clip: text; -webkit-text-fill-color: transparent; }
.hero p { font-size: 1.25rem; color: #94a3b8; margin: 1rem 0 2rem; }
.btn { background: var(--primary); color: white; padding: 0.75rem 2rem; border-radius: 0.75rem; text-decoration: none; font-weight: 600; transition: all 0.3s; }
.btn:hover { transform: translateY(-2px); box-shadow: 0 10px 30px rgba(99,102,241,0.3); }
.features { padding: 6rem 2rem; text-align: center; }
.features h2 { font-size: 2.5rem; margin-bottom: 3rem; }
.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 2rem; max-width: 1200px; margin: 0 auto; }
.card { background: var(--card); padding: 2rem; border-radius: 1rem; border: 1px solid #27272a; transition: all 0.3s; }
.card:hover { transform: translateY(-5px); border-color: var(--primary); }
.card i { font-size: 2rem; color: var(--primary); margin-bottom: 1rem; }
.card h3 { font-size: 1.25rem; margin-bottom: 0.5rem; }
.card p { color: #94a3b8; }
nav { padding: 1rem 2rem; display: flex; justify-content: space-between; align-items: center; position: fixed; top: 0; width: 100%; z-index: 100; backdrop-filter: blur(10px); background: rgba(9,9,11,0.8); }
.logo { font-size: 1.25rem; font-weight: 700; }
footer { padding: 3rem 2rem; text-align: center; border-top: 1px solid #27272a; color: #64748b; }"""
        elif filename.endswith(".js"):
            return """// Split AI Generated
document.addEventListener('DOMContentLoaded', () => {
  // Scroll animations
  const observer = new IntersectionObserver((entries) => {
    entries.forEach(entry => {
      if (entry.isIntersecting) { entry.target.style.opacity = '1'; entry.target.style.transform = 'translateY(0)'; }
    });
  }, { threshold: 0.1 });
  document.querySelectorAll('.card, section').forEach(el => {
    el.style.opacity = '0'; el.style.transform = 'translateY(30px)'; el.style.transition = 'all 0.6s ease';
    observer.observe(el);
  });
  // Navbar scroll effect
  window.addEventListener('scroll', () => {
    const nav = document.querySelector('nav');
    if (nav) nav.style.background = window.scrollY > 50 ? 'rgba(9,9,11,0.95)' : 'rgba(9,9,11,0.8)';
  });
});"""
        return f"/* {filename} - Generated by Split AI */"


class ChatHandler:
    """Chat handler for follow-up modifications."""

    def __init__(self):
        api_key = os.getenv("GEMINI_API_KEY", "")
        if api_key and api_key != "your_gemini_api_key_here":
            genai.configure(api_key=api_key)

        chain = os.getenv("GEMINI_MODEL_CHAIN", "gemini-2.5-flash,gemini-3.1-flash-lite")
        self.model_chain = [m.strip() for m in chain.split(",")]
        logger.info(f"ChatHandler model chain: {self.model_chain}")

    async def chat(self, message: str, files: Dict[str, str], history: list = None) -> dict:
        logger.info(f"Chat: '{message[:80]}'")

        files_context = ""
        for fname, content in files.items():
            files_context += f"\n--- {fname} ---\n{content}\n"

        system_prompt = f"""You are Split AI, an expert web developer.
The user has a website with these files:
{files_context}

User message: {message}

If the user wants code changes, respond with JSON:
{{"type": "modification", "message": "Description of changes", "files": {{"filename.ext": "COMPLETE updated file content"}}}}

If just asking a question:
{{"type": "answer", "message": "Your helpful answer"}}

IMPORTANT: When modifying files, include the ENTIRE file content, not just the changed parts.
Respond with ONLY valid JSON. Make sure all strings are properly escaped."""

        for model_name in self.model_chain:
            try:
                with APITimer(f"chat_{model_name}") as timer:
                    model = genai.GenerativeModel(model_name)
                    response = model.generate_content(
                        system_prompt,
                        generation_config=genai.GenerationConfig(temperature=0.7, max_output_tokens=16384)
                    )
                log_gemini_call(model_name, f"chat:{message[:60]}", True, timer.duration_ms)
                text = response.text.strip()

                # Strip markdown fences
                if text.startswith("```"):
                    lines = text.split("\n")
                    lines = [l for l in lines if not l.strip().startswith("```")]
                    text = "\n".join(lines)

                # Try parsing JSON directly
                try:
                    return json.loads(text)
                except json.JSONDecodeError:
                    pass

                # Try finding JSON object boundaries
                start = text.find("{")
                end = text.rfind("}")
                if start >= 0 and end > start:
                    try:
                        return json.loads(text[start:end + 1])
                    except json.JSONDecodeError:
                        pass

                # Try extracting just the type and message
                logger.warning(f"Chat JSON parse failed, extracting manually")
                if '"modification"' in text:
                    return {"type": "answer", "message": "I'll make those changes. Please click 'Proceed to Build' to regenerate with your updated requirements."}
                elif '"answer"' in text:
                    import re
                    m = re.search(r'"message"\s*:\s*"([^"]*(?:\\"[^"]*)*)"', text)
                    if m:
                        return {"type": "answer", "message": m.group(1).replace('\\"', '"')}

                return {"type": "answer", "message": "I understand your request. Please describe what you'd like to change and I'll help."}

            except Exception as e:
                es = str(e).lower()
                logger.warning(f"Chat error: {str(e)[:100]}")
                if any(k in es for k in ["429", "rate limit", "quota", "503"]):
                    continue
                return {"type": "answer", "message": f"Let me help with that. Could you describe the change you'd like more specifically?"}

        return {"type": "answer", "message": "Models rate-limited. Try again in a moment."}

