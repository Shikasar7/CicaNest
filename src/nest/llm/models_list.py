"""The models an interface offers: GET {base_url}/models, for picking a model name in the console.

OpenAI-compatible interfaces (and most relays) answer {"data": [{"id": …}, …]} with a Bearer key;
Anthropic answers the same shape with an x-api-key (or Bearer, for relays) and the version header.
A Codex subscription is asked with its login file instead of a key.
"""

from __future__ import annotations

from typing import Any

import httpx

from nest import plugin_code
from nest.llm.anthropic import API_VERSION
from nest.llm.base import ProviderError
from nest.llm.codex import Codex
from nest.llm.http import client, status_error, transport_error

MAX_MODELS = 500


def _ids(data: Any) -> list[str]:
    items = data.get("data", data.get("models")) if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise ProviderError("返回的内容里没有模型列表", retryable=False)
    names = (item.get("id") if isinstance(item, dict) else item for item in items)
    return sorted({name for name in names if isinstance(name, str) and name.strip()})[:MAX_MODELS]


async def list_models(
    kind: str,
    base_url: str,
    key: str = "",
    *,
    auth_header: str = "x-api-key",
    auth_file: str = "~/.codex/auth.json",
    proxy: str | None = None,
    wait: float = 15.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[str]:
    """Model ids, sorted (Codex: in its own order). Raises ProviderError (secret-free) when the interface
    can't be asked."""
    if kind == "codex":
        login = Codex(
            name="",
            model="",
            base_url=base_url,
            auth_file=auth_file,
            proxy=proxy,
            timeout=wait,
            transport=transport,
        )
        try:
            return (await login.models())[:MAX_MODELS]
        finally:
            await login.aclose()
    headers: dict[str, str] = {}
    params: dict[str, Any] = {}
    added = plugin_code.MODEL_KINDS.get(kind)
    if added is not None and added.list_models is not None:
        return await added.list_models(base_url, key, proxy=proxy, wait=wait, transport=transport)
    # A plugin's kind without a list of its own, at Google's Gemini address: listed the Gemini way. (Built-in
    # OpenAI kinds there use Google's OpenAI-compatible address, which lists its models the OpenAI way.)
    gemini_like = added is not None and "generativelanguage.googleapis.com" in base_url
    if kind == "gemini" or gemini_like:
        return await _gemini_models(base_url, key, proxy=proxy, wait=wait, transport=transport)
    if kind == "anthropic":
        headers["anthropic-version"] = API_VERSION
        params["limit"] = 1000
        if key:
            headers.update(
                {"authorization": f"Bearer {key}"} if auth_header == "bearer" else {"x-api-key": key}
            )
    elif key:
        headers["authorization"] = f"Bearer {key}"
    async with client(timeout=wait, proxy=proxy, transport=transport) as http:
        try:
            response = await http.get(base_url.rstrip("/") + "/models", headers=headers, params=params)
        except httpx.HTTPError as exc:
            raise transport_error(exc) from exc
    if response.status_code == 404:  # e.g. Volcengine Ark's coding plan has no /models
        raise ProviderError("这个接口不提供模型列表（HTTP 404），模型名请照接口文档填", retryable=False)
    if response.status_code in (401, 403):
        # The usual first try: the address is filled in, the key not yet.
        if not key:
            raise ProviderError(
                "这个接口要密钥：先在「密钥」里填上 API Key，再点「获取列表」", retryable=False
            )
        raise ProviderError(
            f"密钥没通过（HTTP {response.status_code}）：检查有没有复制完整、是不是这家的密钥、有没有过期",
            retryable=False,
        )
    if response.status_code >= 400:
        raise status_error(response, key)
    try:
        return _ids(response.json())
    except ValueError:
        raise ProviderError("返回的不是 JSON，这个地址可能不支持获取模型列表", retryable=False) from None


async def _gemini_models(
    base_url: str, key: str, *, proxy: str | None, wait: float, transport: httpx.AsyncBaseTransport | None
) -> list[str]:
    """Gemini's API lists its models ({"models": [{"name": "models/…", "supportedGenerationMethods": …}]});
    Vertex AI lists none at its address."""
    if "aiplatform.googleapis.com" in base_url or key.lstrip().startswith("{"):
        raise ProviderError(
            "Vertex AI 不提供模型列表，模型名照 Google 的文档填，例如 gemini-4-argon", retryable=False
        )
    headers = {"x-goog-api-key": key} if key else {}
    async with client(timeout=wait, proxy=proxy, transport=transport) as http:
        try:
            response = await http.get(
                base_url.rstrip("/") + "/models", headers=headers, params={"pageSize": 1000}
            )
        except httpx.HTTPError as exc:
            raise transport_error(exc) from exc
    if response.status_code in (400, 401, 403) and not key:
        raise ProviderError("这个接口要密钥：先在「密钥」里填上 API Key，再点「获取列表」", retryable=False)
    if response.status_code >= 400:
        raise status_error(response, key)
    try:
        data = response.json()
    except ValueError:
        raise ProviderError("返回的不是 JSON，这个地址可能不支持获取模型列表", retryable=False) from None
    models = data.get("models") if isinstance(data, dict) else None
    if not isinstance(models, list):
        raise ProviderError("返回的内容里没有模型列表", retryable=False)
    names = {
        str(m["name"]).removeprefix("models/")
        for m in models
        if isinstance(m, dict)
        and isinstance(m.get("name"), str)
        and "generateContent" in (m.get("supportedGenerationMethods") or ["generateContent"])
    }
    return sorted(names)[:MAX_MODELS]
