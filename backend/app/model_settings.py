"""Shared model settings without loading the database or chat runtime."""

import os

ENDPOINTS = {
    "openai": "https://api.openai.com/v1/chat/completions",
    "deepseek": "https://api.deepseek.com/chat/completions",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
    "anthropic": "https://api.anthropic.com/v1/messages",
}


def setting(provider: str, name: str) -> str:
    return os.getenv(f"FORGEPILOT_{provider.upper()}_{name}", "").strip()
