"""Reports AMD verdicts to the emergency service attempt callback."""

from __future__ import annotations

import os
from typing import Any

import aiohttp
from loguru import logger

from emergency_service.security import attempt_token


async def report_amd_result(context: dict[str, Any], verdict: Any) -> None:
    base_url = (os.getenv("EMERGENCY_API_BASE_URL") or "http://localhost:8000").rstrip("/")
    secret = os.getenv("AGENT_CALLBACK_SECRET")
    attempt_id = context.get("attemptId")
    if not secret or not attempt_id:
        logger.warning("Skipping AMD callback — missing AGENT_CALLBACK_SECRET or attemptId")
        return

    url = f"{base_url}/api/v1/emergency/internal/attempts/{attempt_id}/amd"
    token = attempt_token(attempt_id=attempt_id, secret=secret)
    payload = {
        "category": verdict.category.value,
        "reason": verdict.reason,
        "transcript": verdict.transcript,
    }
    try:
        async with aiohttp.ClientSession() as http:
            async with http.post(
                url,
                json=payload,
                headers={"X-Attempt-Token": token},
                timeout=aiohttp.ClientTimeout(total=5),
            ) as resp:
                if resp.status != 200:
                    body = await resp.text()
                    logger.warning(f"AMD callback returned status {resp.status}: {body}")
    except Exception:
        logger.opt(exception=True).warning("Failed to report AMD result to backend")
