"""Gemini API キー階層とクライアント生成の共通ヘルパー。

- 有料キー: GEMINI_API_KEY（TTS・Grounding Search・フォールバック・週次メンテナンス）
- 無料キー: GEMINI_API_KEY_FREE（Grounding Search を使わない LLM 呼び出しの主系。
  未設定なら有料キーに直行）
"""
from __future__ import annotations

import os

from google import genai
from google.genai import types

DEFAULT_TIMEOUT_MS = 120_000

# キー切替（無料→有料）の対象となる HTTP ステータスコード
_FALLBACK_STATUS_CODES = {408, 429, 500, 502, 503, 504}

# 恒久的エラーとして即時失敗するステータスコード
_PERMANENT_STATUS_CODES = {400, 401, 403, 404}


def paid_api_key() -> str:
    """有料キー（GEMINI_API_KEY）を返す。未設定なら明確に失敗させる。"""
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise RuntimeError("GEMINI_API_KEY が設定されていません。")
    return key


def free_api_key() -> str:
    """無料キー（GEMINI_API_KEY_FREE）を返す。未設定なら有料キーを使う。"""
    key = os.environ.get("GEMINI_API_KEY_FREE", "").strip()
    if key:
        return key
    return paid_api_key()


def create_client(
    api_key: str,
    timeout_ms: int = DEFAULT_TIMEOUT_MS,
    api_version: str | None = None,
) -> genai.Client:
    """共通設定で genai.Client を生成する。"""
    http_options = types.HttpOptions(timeout=timeout_ms)
    if api_version:
        http_options = types.HttpOptions(timeout=timeout_ms, api_version=api_version)
    return genai.Client(api_key=api_key, http_options=http_options)


def get_status_code(e: Exception) -> int | None:
    return getattr(e, "code", None) or getattr(e, "status_code", None)


def is_key_fallback_error(e: Exception) -> bool:
    """無料キーから有料キーへ切り替えるべきエラーか判定する。

    429（レート制限・クォータ枯渇）、5xx、408、タイムアウト・接続系は
    切替対象。400/401/403/404 は恒久エラーとして False を返す。
    """
    status_code = get_status_code(e)
    if status_code is not None:
        if status_code in _PERMANENT_STATUS_CODES:
            return False
        if status_code in _FALLBACK_STATUS_CODES:
            return True
        if 400 <= status_code < 500:
            return False
        if status_code >= 500:
            return True
    exc_name = type(e).__name__
    return any(x in exc_name for x in ("Timeout", "Deadline", "Connection", "Retry"))
