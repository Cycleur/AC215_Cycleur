"""Ask Gemini for structured preferences, or use the offline keyword substitute in tests."""
import os

from google import genai
from google.genai import types

from api import fake_llm, usage

GENERATIVE_MODEL = "gemini-3.1-flash-lite"
_client = None


def ask(user_prompt: str, system_instruction: str, response_schema, image: tuple[str, bytes] | None = None) -> str:
    """image: (mime type, bytes) of a photo Gemini sees before the prompt. The offline substitute reads the words only."""
    if os.getenv("LLM_PROVIDER", "gemini") == "mock":
        return fake_llm.fake_ask(user_prompt, system_instruction, response_schema)

    # Create the client only when needed so offline tests do not require credentials.
    global _client
    if _client is None:
        _client = genai.Client(vertexai=True, project=os.environ["GCP_PROJECT"],
                               location=os.getenv("GEMINI_LOCATION", "global"),
                               http_options=types.HttpOptions(timeout=60000))
    model = os.getenv("GEMINI_MODEL", GENERATIVE_MODEL)
    # the schema says which question this is: Preference, Followup or Triage
    with usage.llm_request(f"parse_{response_schema.__name__.lower()}", model) as seen:
        response = _generate(model, user_prompt, system_instruction, response_schema, image)
        seen(response)
    return response.text or ""


def _generate(model, user_prompt, system_instruction, response_schema, image):
    return _client.models.generate_content(
        model=model,
        contents=user_prompt if image is None else [types.Part.from_bytes(data=image[1], mime_type=image[0]), user_prompt],
        config=types.GenerateContentConfig(
            system_instruction=system_instruction,
            temperature=0,
            response_mime_type="application/json",
            response_schema=response_schema,
        ),
    )
