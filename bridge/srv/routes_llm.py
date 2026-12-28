"""OpenAI-compatible (/v1/*) and Gemini v1beta (/v1beta/*) HTTP endpoints."""

from __future__ import annotations

import json
import logging
import time
import uuid
from typing import Any, AsyncGenerator, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from bridge.gemini_sse import DEFAULT_MODELS, build_gemini_chunk, estimate_tokens, extract_latest_user_turn, format_sse_frame
from bridge.protocols.openai_chat import (
    build_openai_chat_completion,
    build_openai_models_response,
    build_openai_stream_chunk,
    format_openai_sse_done,
    format_openai_sse_frame,
    openai_chat_to_gemini_body,
)

from .config_helpers import _parse_conversation_lifecycle_options, _parse_guarded_mcp_options
from .stream_core import stream_turn_chunks

logger = logging.getLogger("gemini_bridge")


def register_llm_routes(app: FastAPI, state: Any, verify_api_auth: Any) -> None:
    @app.get("/v1beta/models")
    async def list_gemini_models_v1beta(request: Request) -> JSONResponse:
        verify_api_auth(request)
        return JSONResponse({"models": DEFAULT_MODELS})

    @app.get("/v1/models")
    async def list_models_v1(request: Request) -> JSONResponse:
        verify_api_auth(request)
        if request.headers.get("x-goog-api-key") and not request.headers.get("authorization"):
            return JSONResponse({"models": DEFAULT_MODELS})
        return JSONResponse(build_openai_models_response())

    @app.post("/v1/chat/completions")
    async def openai_chat_completions(request: Request):
        verify_api_auth(request)
        body = await request.json()
        model_name = str(body.get("model") or "gemini-web").strip() or "gemini-web"
        stream = bool(body.get("stream", False))
        stream_opts = body.get("stream_options") or {}
        include_usage = bool(isinstance(stream_opts, dict) and stream_opts.get("include_usage"))
        guarded_options = _parse_guarded_mcp_options(body)
        lifecycle_options = _parse_conversation_lifecycle_options(body, request.headers)

        gemini_body = openai_chat_to_gemini_body(body)
        completion_id = f"chatcmpl-{uuid.uuid4().hex[:24]}"
        created = int(time.time())

        if stream:
            async def openai_sse_gen() -> AsyncGenerator[str, None]:
                sent_role = False
                last_usage: Optional[Dict[str, int]] = None
                guarded_meta: Optional[Dict[str, Any]] = None
                async for chunk in stream_turn_chunks(state, gemini_body, model_name, guarded_options=guarded_options, lifecycle_options=lifecycle_options):
                    if isinstance(chunk.get("guarded_error"), dict):
                        gerr = chunk["guarded_error"]
                        yield format_openai_sse_frame({
                            "ok": False, "error": gerr.get("error") or "Guarded MCP turn failed",
                            "error_code": gerr.get("error_code") or "turn_error",
                            "dispatch_outcome": gerr.get("dispatch_outcome") or "failed_after_submit",
                            "request_id": gerr.get("request_id") or "",
                        })
                        yield format_openai_sse_done()
                        return
                    if isinstance(chunk.get("guarded_meta"), dict):
                        guarded_meta = chunk["guarded_meta"]
                    if chunk.get("usageMetadata"):
                        last_usage = chunk["usageMetadata"]
                    cands = chunk.get("candidates") or []
                    if not cands:
                        continue
                    for p in (cands[0].get("content") or {}).get("parts") or []:
                        if not isinstance(p, dict) or not (p.get("text") or ""):
                            continue
                        role_val = "assistant" if not sent_role else None
                        sent_role = True
                        kw = {"reasoning_content": p["text"]} if p.get("thought") else {"content": p["text"]}
                        yield format_openai_sse_frame(build_openai_stream_chunk(completion_id, model_name, created, role=role_val, **kw))

                final_frame = build_openai_stream_chunk(completion_id, model_name, created, finish_reason="stop", usage_metadata=last_usage if include_usage else None)
                if guarded_meta is not None:
                    final_frame["x_bridge_meta"] = guarded_meta
                yield format_openai_sse_frame(final_frame)
                yield format_openai_sse_done()

            return StreamingResponse(openai_sse_gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

        answer_parts: List[str] = []
        thought_parts: List[str] = []
        last_usage: Optional[Dict[str, int]] = None
        guarded_meta: Optional[Dict[str, Any]] = None
        async for chunk in stream_turn_chunks(state, gemini_body, model_name, guarded_options=guarded_options, lifecycle_options=lifecycle_options):
            if isinstance(chunk.get("guarded_error"), dict):
                gerr = chunk["guarded_error"]
                ec = str(gerr.get("error_code") or "turn_error")
                sc = 503 if ec in {"offline", "no_tab"} else 409 if ec in {"busy", "composer_dirty"} else 429 if ec == "rate_limited" else 400 if ec in {"invalid_args", "mode_mismatch"} else 502
                return JSONResponse(
                    {"ok": False, "error": gerr.get("error") or "Guarded MCP turn failed", "error_code": ec, "dispatch_outcome": gerr.get("dispatch_outcome") or "failed_after_submit", "request_id": gerr.get("request_id") or ""},
                    status_code=sc,
                )
            if isinstance(chunk.get("guarded_meta"), dict):
                guarded_meta = chunk["guarded_meta"]
            if chunk.get("usageMetadata"):
                last_usage = chunk["usageMetadata"]
            cands = chunk.get("candidates") or []
            if not cands:
                continue
            for p in (cands[0].get("content") or {}).get("parts") or []:
                if isinstance(p, dict) and p.get("text"):
                    (thought_parts if p.get("thought") else answer_parts).append(p["text"])

        resp_payload = build_openai_chat_completion(
            model=model_name, content="".join(answer_parts), reasoning_content="".join(thought_parts),
            usage_metadata=last_usage, completion_id=completion_id,
        )
        if guarded_meta is not None:
            resp_payload["x_bridge_meta"] = guarded_meta
        return JSONResponse(resp_payload)

    @app.get("/v1beta/models/{model_name}")
    @app.get("/v1/models/{model_name}")
    async def get_gemini_model(model_name: str, request: Request) -> JSONResponse:
        verify_api_auth(request)
        for m in DEFAULT_MODELS:
            if m["name"] in {f"models/{model_name}", model_name}:
                return JSONResponse(m)
        return JSONResponse({
            "name": f"models/{model_name}", "version": "1.0", "displayName": f"Gemini Web Bridge ({model_name})",
            "inputTokenLimit": 1048576, "outputTokenLimit": 65536,
            "supportedGenerationMethods": ["generateContent", "streamGenerateContent", "countTokens"],
        })

    @app.post("/v1beta/models/{model_action:path}")
    @app.post("/v1/models/{model_action:path}")
    async def handle_gemini_model_action(model_action: str, request: Request):
        verify_api_auth(request)
        if ":" not in model_action:
            raise HTTPException(status_code=404, detail="Unsupported model endpoint.")
        model_name, action = model_action.rsplit(":", 1)
        body = await request.json()

        if action == "countTokens":
            parsed = extract_latest_user_turn(body)
            return JSONResponse({"totalTokens": estimate_tokens(parsed.text) + len(parsed.images) * 258})

        cli_cwd = str(request.headers.get("x-gwb-cwd") or "").strip()
        if action == "streamGenerateContent":
            if (request.query_params.get("alt") or "").lower() == "sse":
                async def sse_gen() -> AsyncGenerator[str, None]:
                    try:
                        async for chunk in stream_turn_chunks(state, body, model_name, cli_cwd=cli_cwd):
                            yield format_sse_frame(chunk)
                    except Exception as exc:
                        logger.exception("Unhandled error in SSE stream: %s", exc)
                        err_ch = build_gemini_chunk(
                            f"\n\n**Bridge Server Error:** `{type(exc).__name__}: {exc}`",
                            finish_reason="STOP",
                            model_version=model_name,
                        )
                        err_ch["bridgeError"] = {"code": "server_error", "error": str(exc)}
                        yield format_sse_frame(err_ch)
                return StreamingResponse(sse_gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

            async def json_arr_gen() -> AsyncGenerator[str, None]:
                yield "["
                first = True
                async for chunk in stream_turn_chunks(state, body, model_name, cli_cwd=cli_cwd):
                    if not first:
                        yield ",\n"
                    first = False
                    yield json.dumps(chunk, ensure_ascii=False)
                yield "]"
            return StreamingResponse(json_arr_gen(), media_type="application/json")

        if action == "generateContent":
            texts: List[str] = []
            last_usage: Optional[Dict[str, int]] = None
            async for chunk in stream_turn_chunks(state, body, model_name, cli_cwd=cli_cwd):
                cands = chunk.get("candidates") or []
                if cands:
                    for p in (cands[0].get("content") or {}).get("parts") or []:
                        if isinstance(p, dict) and p.get("text") and not p.get("thought"):
                            texts.append(p["text"])
                if chunk.get("usageMetadata"):
                    last_usage = chunk["usageMetadata"]
            return JSONResponse(build_gemini_chunk("".join(texts), finish_reason="STOP", usage_metadata=last_usage, model_version=model_name))

        raise HTTPException(status_code=404, detail=f"Unknown Gemini action: {action}")
