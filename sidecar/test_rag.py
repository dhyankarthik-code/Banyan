import asyncio
import os
import sys

# Ensure sidecar is in path
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from rag_engine import CFRagEngine

async def test():
    # Make sure we have the OpenAI key
    openai_key = os.getenv("OPENAI_API_KEY")
    if not openai_key:
        print("Set OPENAI_API_KEY environment variable first")
        return

    engine = CFRagEngine(openai_api_key=openai_key)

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
