"""Run inside the demo API container. No provider requests or credential output."""

import asyncio

from app.infrastructure.ai.chat.gemini_chat import GeminiChatModel
from app.infrastructure.ai.cloud_vlm.qwen_client import QwenVLMReceiptExtractor


async def main():
    qwen = QwenVLMReceiptExtractor()
    try:
        if qwen.is_mock or qwen.base_url != "https://mkp-api.fptcloud.com/v1":
            raise SystemExit("FPT Qwen is not configured. Start with --cloud.")
        gemini = GeminiChatModel()
        try:
            if gemini.is_mock:
                raise SystemExit("Gemini is not configured. Start with --cloud.")
        finally:
            await gemini.aclose()
    finally:
        await qwen.aclose()
    print("FPT Qwen and Gemini clients configured (no remote requests).")


if __name__ == "__main__":
    asyncio.run(main())
