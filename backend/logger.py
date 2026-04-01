"""
Split AI Logger Module
Central logging system that stores all processes, API calls, errors, and events.
Logs go to both console and a log file for debugging.
"""

import logging
import os
import sys
import json
import time
from datetime import datetime
from pathlib import Path
from functools import wraps
from dotenv import load_dotenv

load_dotenv(override=True)

# ── Log directory setup ──
LOG_DIR = Path(__file__).parent / "logs"
LOG_DIR.mkdir(exist_ok=True)

LOG_FILE = os.getenv("LOG_FILE", "logs/split_ai.log")
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")

# Resolve relative path
if not os.path.isabs(LOG_FILE):
    LOG_FILE = str(Path(__file__).parent / LOG_FILE)


def setup_logger(name: str = "split_ai") -> logging.Logger:
    """
    Create and configure the main application logger.
    Outputs to both console and file with detailed formatting.
    """
    logger = logging.getLogger(name)

    # Prevent duplicate handlers
    if logger.handlers:
        return logger

    logger.setLevel(getattr(logging, LOG_LEVEL.upper(), logging.INFO))

    # ── File Handler (detailed) ──
    file_handler = logging.FileHandler(LOG_FILE, encoding="utf-8")
    file_handler.setLevel(logging.DEBUG)  # File always gets everything
    file_formatter = logging.Formatter(
        "[%(asctime)s] [%(levelname)-8s] [%(name)s:%(funcName)s:%(lineno)d] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S"
    )
    file_handler.setFormatter(file_formatter)

    # ── Console Handler (concise) ──
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(logging.INFO)
    console_formatter = logging.Formatter(
        "%(asctime)s | %(levelname)-8s | %(message)s",
        datefmt="%H:%M:%S"
    )
    console_handler.setFormatter(console_formatter)

    logger.addHandler(file_handler)
    logger.addHandler(console_handler)

    return logger


# ── Global logger instance ──
logger = setup_logger()


def log_api_call(endpoint: str, method: str, body: dict = None, response_status: int = None):
    """Log an incoming API request"""
    logger.info(f"API {method} {endpoint} | status={response_status}")
    if body:
        # Truncate large bodies
        body_str = json.dumps(body, default=str)
        if len(body_str) > 500:
            body_str = body_str[:500] + "...(truncated)"
        logger.debug(f"  Request body: {body_str}")


def log_gemini_call(model: str, prompt_preview: str, success: bool, duration_ms: float, error: str = None):
    """Log a Gemini API call with timing and result"""
    status = "SUCCESS" if success else "FAILED"
    logger.info(f"GEMINI [{status}] model={model} | {duration_ms:.0f}ms | prompt: {prompt_preview[:100]}...")
    if error:
        logger.error(f"  Gemini error: {error}")


def log_model_fallback(from_model: str, to_model: str, reason: str):
    """Log when model degrades/falls back"""
    logger.warning(f"MODEL FALLBACK: {from_model} → {to_model} | reason: {reason}")


def log_file_generated(filename: str, size_bytes: int):
    """Log when a file is generated and saved"""
    logger.info(f"FILE GENERATED: {filename} ({size_bytes} bytes)")


def log_sse_event(event_type: str, detail: str = ""):
    """Log SSE streaming events"""
    logger.debug(f"SSE event: {event_type} | {detail}")


def log_error(context: str, error: Exception):
    """Log an error with full traceback"""
    logger.error(f"ERROR in {context}: {type(error).__name__}: {str(error)}", exc_info=True)


def log_session_event(event: str, detail: str = ""):
    """Log session-level events (reset, new project, etc.)"""
    logger.info(f"SESSION: {event} | {detail}")


class APITimer:
    """Context manager to time API/Gemini calls"""

    def __init__(self, label: str):
        self.label = label
        self.start = None
        self.duration_ms = 0

    def __enter__(self):
        self.start = time.time()
        return self

    def __exit__(self, *args):
        self.duration_ms = (time.time() - self.start) * 1000
        logger.debug(f"TIMER [{self.label}]: {self.duration_ms:.0f}ms")
