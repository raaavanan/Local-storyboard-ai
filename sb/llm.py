"""Minimal OpenAI-compatible chat client with key discovery.

Providers: Token Harbor (cloud) and LM Studio (local, http://127.0.0.1:1234).
If the env var is missing, falls back to the key OpenCode already stores in
~/.config/opencode/service.json so there is only one place to manage it.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

import httpx

SERVICE_JSON = Path.home() / ".config" / "opencode" / "service.json"
LMS = Path.home() / ".lmstudio" / "bin" / "lms"


def find_key(env_name: str) -> str:
    if os.environ.get(env_name):
        return os.environ[env_name]
    try:
        data = json.loads(SERVICE_JSON.read_text())
        env = data.get("env", {})
        if env.get(env_name):
            return env[env_name]
    except Exception:
        pass
    raise SystemExit(
        f"missing API key: set ${env_name} or add it to {SERVICE_JSON}"
    )


class LLM:
    def __init__(self, cfg: dict, provider: str | None = None, model: str | None = None):
        sect = cfg["llm"]
        self.provider = provider or sect["provider"]
        conf = sect.get(self.provider, {})
        self.model = model or conf.get("model") or sect["model"]
        self.base_url = conf.get("base_url", "").rstrip("/")
        self.timeout = float(conf.get("timeout") or sect.get("timeout", 240))
        self.key = None
        if conf.get("api_key_env"):
            self.key = find_key(conf["api_key_env"])

    # -- internals ---------------------------------------------------------
    def _start_server(self) -> None:
        print("lmstudio: server down, starting...")
        subprocess.run([str(LMS), "server", "start", "--port", "1234"],
                       check=True, capture_output=True, timeout=120)

    def _load_model(self) -> None:
        print(f"lmstudio: loading {self.model} (first load can take a minute)...")
        subprocess.run(
            [str(LMS), "load", self.model, "--gpu", "max", "-c", "32768",
             "--ttl", "900", "-y"],
            check=True, capture_output=True, timeout=1800,
        )

    def _call(self, c: httpx.Client, url: str, headers: dict, body: dict,
              json_mode: bool) -> httpx.Response:
        try:
            r = c.post(url, headers=headers, json=body)
        except httpx.ConnectError:
            if self.provider != "lmstudio":
                raise
            self._start_server()
            for _ in range(90):
                try:
                    r = c.post(url, headers=headers, json=body)
                    break
                except httpx.ConnectError:
                    time.sleep(1)
            else:
                raise SystemExit("lmstudio: server did not come up")
        if json_mode and r.status_code in (400, 422):
            # some gateways reject response_format; retry without it
            body.pop("response_format", None)
            r = c.post(url, headers=headers, json=body)
        return r

    # -- public ------------------------------------------------------------
    def chat(self, messages: list[dict], json_mode: bool = False) -> str:
        headers = {"Content-Type": "application/json"}
        if self.key:
            headers["Authorization"] = f"Bearer {self.key}"
        body = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.4,
            "max_tokens": 8000,
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        url = f"{self.base_url}/chat/completions"

        with httpx.Client(timeout=self.timeout) as c:
            r = self._call(c, url, headers, body, json_mode)
            if (self.provider == "lmstudio" and r.status_code == 400
                    and "No models loaded" in r.text):
                self._load_model()
                r = self._call(c, url, headers, body, json_mode)
            if r.status_code >= 400:
                raise SystemExit(f"LLM error {r.status_code}: {r.text[:600]}")
            return r.json()["choices"][0]["message"]["content"]


def extract_json(text: str) -> dict:
    """Pull the first JSON object out of a model reply (handles fences/prose)."""
    text = text.strip()
    if text.startswith("```"):
        text = text.split("```", 2)[1]
        if text.startswith("json"):
            text = text[4:]
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object found in model reply")
    return json.loads(text[start : end + 1])
