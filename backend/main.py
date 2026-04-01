"""
Split AI Backend - FastAPI Application
Voice/text-driven website builder API with SSE streaming
Primary: Ollama (qwen2.5-coder:7b, free) | Fallback: Google Gemini API
"""

from fastapi import FastAPI, Request, UploadFile, File, Form
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse, JSONResponse, HTMLResponse, FileResponse
import json
import asyncio
import os
from pathlib import Path
from typing import Optional
from datetime import datetime
import google.generativeai as genai
from dotenv import load_dotenv

load_dotenv(override=True)
genai.configure(api_key=os.getenv('GEMINI_API_KEY', ''))

from generators.plan_generator import PlanGenerator
from generators.ollama_generator import OllamaCodeGenerator, is_ollama_available
from generators.gemini_generator import ChatHandler
from logger import logger, log_api_call, log_error, log_session_event

# Initialize FastAPI app
app = FastAPI(title="Split AI", version="3.0.0")

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Components — Ollama primary (free), Gemini fallback (built into OllamaCodeGenerator)
plan_generator = PlanGenerator()
code_generator = OllamaCodeGenerator()
chat_handler = ChatHandler()

# Directories
OUTPUT_DIR = Path(__file__).parent / "generated_output"
OUTPUT_DIR.mkdir(exist_ok=True)
PROJECTS_DIR = Path(__file__).parent / "projects"
PROJECTS_DIR.mkdir(exist_ok=True)
PROJECTS_FILE = PROJECTS_DIR / "projects.json"

# In-memory session
current_session = {
    "plan": None,
    "files": {},
    "chat_history": [],
    "prompt": "",
    "project_id": None,
}


def _load_projects() -> list:
    if PROJECTS_FILE.exists():
        try:
            return json.loads(PROJECTS_FILE.read_text())
        except:
            return []
    return []


def _save_projects(projects: list):
    PROJECTS_FILE.write_text(json.dumps(projects, indent=2, default=str))


def _save_current_project():
    if not current_session.get("plan"):
        return
    projects = _load_projects()
    pid = current_session.get("project_id") or f"proj_{int(datetime.now().timestamp())}"
    current_session["project_id"] = pid

    proj_dir = PROJECTS_DIR / pid
    proj_dir.mkdir(exist_ok=True)
    for fname, content in current_session.get("files", {}).items():
        (proj_dir / fname).write_text(content, encoding="utf-8")

    plan = current_session["plan"]
    entry = {
        "id": pid,
        "name": plan.get("projectName", "Untitled"),
        "description": plan.get("description", ""),
        "prompt": current_session.get("prompt", ""),
        "plan": plan,
        "files": list(current_session.get("files", {}).keys()),
        "createdAt": datetime.now().isoformat(),
    }
    projects = [p for p in projects if p.get("id") != pid]
    projects.insert(0, entry)
    _save_projects(projects)
    log_session_event("project_saved", pid)


@app.on_event("startup")
async def startup_event():
    ollama_ok = await is_ollama_available()
    logger.info("=" * 60)
    logger.info("Split AI Backend v3.0")
    logger.info(f"  Engine: {'Ollama (qwen2.5-coder:7b) — FREE' if ollama_ok else 'Gemini API (fallback)'}")
    logger.info(f"  Log: {Path(__file__).parent / 'logs' / 'split_ai.log'}")
    logger.info("=" * 60)


@app.get("/")
async def root():
    ollama_ok = await is_ollama_available()
    return {
        "status": "ok",
        "message": "Split AI Backend is running",
        "primary_model": "qwen2.5-coder (Ollama/Free)" if ollama_ok else "Gemini 2.5 Flash",
        "ollama": "available" if ollama_ok else "offline",
    }


# ── Plan ──
@app.post("/api/plan")
async def generate_plan(request: Request):
    try:
        body = await request.json()
        prompt = body.get("prompt", "")
        image_b64 = body.get("image", None)
        log_api_call("/api/plan", "POST", {"prompt": prompt[:100]})

        if not prompt:
            return JSONResponse(status_code=400, content={"error": "No prompt provided"})

        image_data = None
        if image_b64:
            import base64
            image_data = base64.b64decode(image_b64)

        plan = await plan_generator.generate_plan(prompt, image_data)

        project_id = f"proj_{int(datetime.now().timestamp())}"
        current_session["plan"] = plan
        current_session["prompt"] = prompt
        current_session["files"] = {}
        current_session["chat_history"] = []
        current_session["project_id"] = project_id
        log_session_event("plan_created", plan.get("projectName", ""))

        return {"plan": plan, "projectId": project_id}

    except Exception as e:
        log_error("/api/plan", e)
        return JSONResponse(status_code=500, content={"error": str(e)})


# ── Generate Code (SSE) ──
@app.post("/api/generate")
async def generate_code(request: Request):
    body = await request.json()
    prompt = body.get("prompt", current_session.get("prompt", ""))
    plan = body.get("plan", current_session.get("plan"))
    log_api_call("/api/generate", "POST", {"prompt": prompt[:80]})

    if not prompt or not plan:
        return JSONResponse(status_code=400, content={"error": "Need prompt and plan"})

    current_session["prompt"] = prompt
    current_session["plan"] = plan

    async def event_stream():
        try:
            file_contents = {}
            current_fname = None

            async for event in code_generator.generate(prompt, plan, OUTPUT_DIR):
                if event.get("type") == "file_start":
                    current_fname = event.get("filename")
                    file_contents[current_fname] = ""
                elif event.get("type") == "code_chunk" and current_fname:
                    file_contents[current_fname] += event.get("content", "")
                elif event.get("type") == "file_complete":
                    current_fname = None

                yield f"data: {json.dumps(event)}\n\n"
                await asyncio.sleep(0.01)

            current_session["files"] = file_contents
            _save_current_project()
            yield "data: [DONE]\n\n"

        except Exception as e:
            log_error("/api/generate", e)
            yield f"data: {json.dumps({'type': 'error', 'message': str(e)})}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "Access-Control-Allow-Origin": "*"},
    )


# ── Files ──
@app.get("/api/files")
async def list_files():
    files = {}
    for fname, content in current_session.get("files", {}).items():
        files[fname] = {"name": fname, "size": len(content), "content": content}
    if not files and OUTPUT_DIR.exists():
        for f in OUTPUT_DIR.iterdir():
            if f.is_file() and not f.name.startswith("."):
                content = f.read_text(encoding="utf-8")
                files[f.name] = {"name": f.name, "size": len(content), "content": content}
    return {"files": files}


@app.get("/api/files/{filename}")
async def get_file(filename: str):
    if filename in current_session.get("files", {}):
        return {"filename": filename, "content": current_session["files"][filename]}
    fp = OUTPUT_DIR / filename
    if fp.exists():
        return {"filename": filename, "content": fp.read_text(encoding="utf-8")}
    return JSONResponse(status_code=404, content={"error": "Not found"})


# ── Chat ──
@app.post("/api/chat")
async def chat_with_ai(request: Request):
    try:
        body = await request.json()
        message = body.get("message", "")
        log_api_call("/api/chat", "POST", {"message": message[:80]})

        if not message:
            return JSONResponse(status_code=400, content={"error": "No message"})

        current_session["chat_history"].append({"role": "user", "text": message})

        files = current_session.get("files", {})
        if not files:
            for f in OUTPUT_DIR.iterdir():
                if f.is_file() and not f.name.startswith("."):
                    files[f.name] = f.read_text(encoding="utf-8")

        result = await chat_handler.chat(message, files, current_session.get("chat_history"))

        if result.get("type") == "modification" and "files" in result:
            for fname, content in result["files"].items():
                current_session["files"][fname] = content
                (OUTPUT_DIR / fname).write_text(content, encoding="utf-8")
            _save_current_project()

        current_session["chat_history"].append({"role": "ai", "text": result.get("message", "")})
        return result

    except Exception as e:
        log_error("/api/chat", e)
        return JSONResponse(status_code=500, content={"error": str(e)})


# ── Preview (serves generated files directly via FastAPI) ──
@app.get("/api/preview/{filename:path}")
async def preview_file(filename: str):
    if not filename or filename == "" or filename == "/":
        filename = "index.html"

    content_type_map = {".html": "text/html", ".css": "text/css", ".js": "application/javascript", ".json": "application/json"}
    ext = "." + filename.rsplit(".", 1)[-1] if "." in filename else ".html"
    ctype = content_type_map.get(ext, "text/plain")

    # Session first
    if filename in current_session.get("files", {}):
        return HTMLResponse(content=current_session["files"][filename], media_type=ctype)

    # Disk
    fp = OUTPUT_DIR / filename
    if fp.exists() and fp.is_file():
        if ext in [".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".webp"]:
            return FileResponse(fp)
        return HTMLResponse(content=fp.read_text(encoding="utf-8"), media_type=ctype)

    return HTMLResponse(content="<h1>File not found</h1>", status_code=404)


# ── Projects ──
@app.get("/api/projects")
async def list_projects():
    return {"projects": _load_projects()}


@app.get("/api/projects/{project_id}")
async def get_project(project_id: str):
    projects = _load_projects()
    project = next((p for p in projects if p.get("id") == project_id), None)
    if not project:
        return JSONResponse(status_code=404, content={"error": "Not found"})

    proj_dir = PROJECTS_DIR / project_id
    files = {}
    if proj_dir.exists():
        for f in proj_dir.iterdir():
            if f.is_file():
                files[f.name] = f.read_text(encoding="utf-8")

    for fname, content in files.items():
        (OUTPUT_DIR / fname).write_text(content, encoding="utf-8")

    current_session["plan"] = project.get("plan")
    current_session["prompt"] = project.get("prompt", "")
    current_session["files"] = files
    current_session["project_id"] = project_id
    current_session["chat_history"] = []

    return {"project": project, "files": files}


@app.delete("/api/projects/{project_id}")
async def delete_project(project_id: str):
    projects = _load_projects()
    projects = [p for p in projects if p.get("id") != project_id]
    _save_projects(projects)
    proj_dir = PROJECTS_DIR / project_id
    if proj_dir.exists():
        import shutil
        shutil.rmtree(proj_dir)
    return {"status": "deleted"}


# ── Session recovery ──
@app.get("/api/session")
async def get_session():
    return {
        "plan": current_session.get("plan"),
        "files": current_session.get("files", {}),
        "prompt": current_session.get("prompt", ""),
        "projectId": current_session.get("project_id"),
        "hasProject": bool(current_session.get("files")),
    }


# ── Save file (from code editor) ──
@app.post("/api/save-file")
async def save_file(request: Request):
    data = await request.json()
    filename = data.get("filename")
    content = data.get("content", "")
    if not filename:
        return {"error": "filename required"}
    # Save to output dir
    (OUTPUT_DIR / filename).write_text(content, encoding="utf-8")
    # Update session
    current_session["files"][filename] = content
    logger.info(f"File saved: {filename} ({len(content)} chars)")
    return {"status": "saved", "filename": filename}


# ── Prompt enhancer ──
@app.post("/api/enhance-prompt")
async def enhance_prompt(request: Request):
    data = await request.json()
    prompt = data.get("prompt", "")
    if not prompt:
        return {"enhanced": prompt}
    try:
        enhance_system = f"""You are a prompt enhancer for a website builder AI. 
Take the user's simple website idea and expand it into a detailed, specific prompt.
Add details about: sections needed, style preferences, target audience, features, and content type.
Keep it under 200 words. Output ONLY the enhanced prompt, no explanations.

User idea: {prompt}

Enhanced prompt:"""
        model = genai.GenerativeModel("gemini-2.5-flash")
        response = model.generate_content(
            enhance_system,
            generation_config=genai.GenerationConfig(temperature=0.7, max_output_tokens=300)
        )
        enhanced = response.text.strip()
        logger.info(f"Prompt enhanced: '{prompt[:40]}' -> '{enhanced[:60]}'")
        return {"enhanced": enhanced, "original": prompt}
    except Exception as e:
        logger.warning(f"Prompt enhance failed: {e}")
        return {"enhanced": prompt, "original": prompt}


# ── Reset ──
@app.post("/api/reset")
async def reset_session():
    current_session["plan"] = None
    current_session["files"] = {}
    current_session["chat_history"] = []
    current_session["prompt"] = ""
    current_session["project_id"] = None
    for f in OUTPUT_DIR.iterdir():
        if f.is_file():
            f.unlink()
    log_session_event("session_reset", "cleared")
    return {"status": "reset"}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
