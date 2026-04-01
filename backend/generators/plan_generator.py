"""
Plan Generator Module
Uses Google Gemini API to generate a project plan from user prompt.
Includes auto model fallback and comprehensive logging.
"""

import json
import os
import time
import google.generativeai as genai
from dotenv import load_dotenv
from logger import logger, log_gemini_call, log_model_fallback, log_error, APITimer

load_dotenv(override=True)


class PlanGenerator:
    """
    Generates a structured project plan from a user's text prompt.
    Auto-degrades model if rate limit is hit.
    """

    def __init__(self):
        api_key = os.getenv("GEMINI_API_KEY", "")
        if api_key and api_key != "your_gemini_api_key_here":
            genai.configure(api_key=api_key)
            logger.info("PlanGenerator initialized with API key")
        else:
            logger.warning("PlanGenerator: No valid API key found!")

        # Model fallback chain
        chain = os.getenv("GEMINI_MODEL_CHAIN", "gemini-2.0-flash,gemini-1.5-flash,gemini-1.5-flash-8b")
        self.model_chain = [m.strip() for m in chain.split(",")]
        self.current_model_index = 0
        logger.info(f"Model chain: {self.model_chain}")

    def _get_current_model(self) -> str:
        return self.model_chain[min(self.current_model_index, len(self.model_chain) - 1)]

    def _try_next_model(self, reason: str) -> str:
        """Move to next model in chain. Returns new model name."""
        old_model = self._get_current_model()
        if self.current_model_index < len(self.model_chain) - 1:
            self.current_model_index += 1
            new_model = self._get_current_model()
            log_model_fallback(old_model, new_model, reason)
            return new_model
        else:
            logger.error(f"All models exhausted! Last model: {old_model} | reason: {reason}")
            return old_model

    async def generate_plan(self, prompt: str, image_data: bytes = None) -> dict:
        """
        Generate a project plan from user prompt.
        Automatically tries fallback models on rate limit errors.
        """
        logger.info(f"Plan generation requested: '{prompt[:80]}...'")

        system_prompt = """You are Split AI, an expert web developer assistant.
Given a user's description of a website they want to build, generate a structured project plan.

You MUST respond with ONLY valid JSON in this exact format (no markdown, no code fences):
{
  "projectName": "Short project name",
  "description": "Brief description of the project",
  "tasks": [
    "Task 1 description",
    "Task 2 description"
  ],
  "files": [
    {
      "name": "index.html",
      "description": "Main HTML file with page structure"
    },
    {
      "name": "style.css",
      "description": "Stylesheet for the page"
    }
  ]
}

Rules:
- Generate 8-15 specific, actionable tasks
- Always include index.html and style.css
- Add script.js only if interactivity is needed
- Tasks should be specific to what the user asked for
- Keep file count to 1-3 files (HTML, CSS, optional JS)
- Make the project name descriptive but short"""

        # Try each model in the chain
        last_error = None
        attempts = 0

        while self.current_model_index < len(self.model_chain):
            model_name = self._get_current_model()
            attempts += 1

            try:
                with APITimer(f"plan_generation_{model_name}") as timer:
                    model = genai.GenerativeModel(model_name)

                    parts = [f"User request: {prompt}"]

                    if image_data:
                        import PIL.Image
                        import io
                        image = PIL.Image.open(io.BytesIO(image_data))
                        parts.insert(0, image)
                        parts.append("\nAlso use the uploaded wireframe/design image as reference.")
                        logger.info("Image wireframe attached to plan request")

                    response = model.generate_content(
                        [system_prompt] + parts,
                        generation_config=genai.GenerationConfig(
                            temperature=0.7,
                            max_output_tokens=2048,
                        )
                    )

                log_gemini_call(model_name, prompt[:100], True, timer.duration_ms)

                # Parse response
                response_text = response.text.strip()
                logger.debug(f"Raw plan response ({len(response_text)} chars): {response_text[:200]}...")

                # Clean markdown fences
                if response_text.startswith("```"):
                    lines = response_text.split("\n")
                    lines = [l for l in lines if not l.strip().startswith("```")]
                    response_text = "\n".join(lines)

                plan = json.loads(response_text)

                # Validate
                if "tasks" not in plan:
                    plan["tasks"] = ["Setup HTML structure", "Add styling", "Complete implementation"]
                if "files" not in plan:
                    plan["files"] = [
                        {"name": "index.html", "description": "Main HTML file"},
                        {"name": "style.css", "description": "Stylesheet"}
                    ]
                if "projectName" not in plan:
                    plan["projectName"] = "Generated Project"

                logger.info(f"Plan generated: '{plan['projectName']}' | {len(plan['tasks'])} tasks | {len(plan['files'])} files")
                return plan

            except json.JSONDecodeError as e:
                logger.warning(f"JSON parse error from {model_name}: {e}")
                log_gemini_call(model_name, prompt[:100], False, timer.duration_ms if timer else 0, f"JSON parse error: {e}")
                # Don't switch model for parse errors — return fallback plan
                return self._fallback_plan(prompt)

            except Exception as e:
                error_str = str(e).lower()
                log_gemini_call(model_name, prompt[:100], False, timer.duration_ms if timer else 0, str(e))
                last_error = e

                # Check if it's a rate limit / quota error
                if any(keyword in error_str for keyword in ["429", "rate limit", "quota", "resource exhausted", "too many requests"]):
                    self._try_next_model(f"Rate limit: {str(e)[:100]}")
                    continue
                elif any(keyword in error_str for keyword in ["503", "500", "unavailable", "overloaded"]):
                    self._try_next_model(f"Server error: {str(e)[:100]}")
                    continue
                else:
                    log_error("plan_generation", e)
                    raise Exception(f"Plan generation failed: {str(e)}")

        # All models exhausted
        logger.error(f"All {attempts} model attempts failed. Last error: {last_error}")
        raise Exception(f"All models exhausted after {attempts} attempts. Last error: {str(last_error)}")

    def _fallback_plan(self, prompt: str) -> dict:
        """Return a basic fallback plan when AI response can't be parsed"""
        logger.warning("Using fallback plan due to parsing error")
        return {
            "projectName": "Generated Website",
            "description": prompt,
            "tasks": [
                "Setup HTML5 structure",
                "Create navigation bar",
                "Implement hero section",
                "Add content sections",
                "Style with CSS",
                "Add responsive design",
                "Implement interactive features"
            ],
            "files": [
                {"name": "index.html", "description": "Main HTML file"},
                {"name": "style.css", "description": "Stylesheet"},
                {"name": "script.js", "description": "JavaScript for interactivity"}
            ]
        }
