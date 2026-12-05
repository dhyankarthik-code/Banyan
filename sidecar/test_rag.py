import asyncio
import os
import sys

# Ensure sidecar is in path
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from llm import LlmClient, parse_settings
from rag_engine import CFRagEngine

async def test():
    api_key = os.getenv("CF_LLM_API_KEY") or os.getenv("OPENAI_API_KEY")
    if not api_key:
        print("Set CF_LLM_API_KEY (and CF_LLM_PROVIDER / CF_LLM_LIVE_MODEL) first")
        return

    engine = CFRagEngine(llm=LlmClient(parse_settings({
        "provider": os.getenv("CF_LLM_PROVIDER", "openai"),
        "base_url": os.getenv("CF_LLM_BASE_URL", ""),
        "api_key": api_key,
        "live_model": os.getenv("CF_LLM_LIVE_MODEL", "gpt-6-luna"),
    })))

    print("Loading the persisted index and executing test query...")

    question = "What services do we offer?"

    try:
        async for token, sources in engine.stream_answer(question):
            print(token, end="", flush=True)
            if sources:
                print(f"\n[Sources: {sources}]")
        print("\nFinished successfully.")
    except Exception as e:
        print(f"\nError: {e}")

if __name__ == "__main__":
    asyncio.run(test())
