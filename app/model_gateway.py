"""Single-request, loopback-only credentials. No redirects, ambient proxy or key store."""
import http.client
import ipaddress
import json
import os
import re
import socket
import ssl
from urllib.parse import urlsplit

from fastapi import Request

from app.core.errors import ApiError
from app.llm_mcp_adapters import LLMMCPAdapter, OpenAICompatibleTransport
from app.models.contracts import AgentCommandRequest, ModelProvider


def require_local(request: Request):
    origin = request.headers.get("origin")
    local = {"localhost", "127.0.0.1", "::1", "testserver", "testclient"}
    if (request.url.hostname not in local or not request.client or request.client.host not in local
            or (origin and origin != f"{request.url.scheme}://{request.url.netloc}")
            or request.headers.get("sec-fetch-site") == "cross-site"):
        raise ApiError("LOCAL_ONLY", "请通过本机工作台配置模型", {}, 403)


def endpoint(url: str) -> tuple[str, str]:
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        if (parts.scheme == "https" and parts.port in (None, 443)
                and re.fullmatch(r"[a-z0-9.-]+(?::443)?", parts.netloc.lower())
                and "." in host and not parts.query and not parts.fragment
                and re.fullmatch(r"[/a-zA-Z0-9_.-]*", parts.path) and ".." not in parts.path):
            path = parts.path.rstrip("/")
            if not path.endswith("/chat/completions"):
                path = (path or "/v1") + "/chat/completions"
            return host, path
    except ValueError:
        pass
    raise ApiError("INVALID_ENDPOINT", "请填写公网 HTTPS 服务地址，不要包含密钥、参数或非标准端口", {}, 422)


def resolve_public(host: str) -> str:
    # Connect to the checked address, keeping the DNS name for TLS certificate verification.
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    for *_, address in addresses:
        ip = ipaddress.ip_address(address[0])
        if (not ip.is_global or ip.is_multicast or getattr(ip, "ipv4_mapped", None)
                or (ip.version == 6 and (ip.sixtofour or ip.teredo or ip in ipaddress.ip_network("64:ff9b::/96")))):
            raise ValueError("non-public address")
    return addresses[0][4][0]


class PublicTransport(OpenAICompatibleTransport):
    use_tools = False  # Public JSON-only providers need not support function calling.

    def post(self, body, api_key, timeout_seconds):
        host, path = endpoint(self.endpoint)
        address = resolve_public(host)
        client = http.client.HTTPSConnection(host, timeout=timeout_seconds)
        try:
            with socket.create_connection((address, 443), timeout=timeout_seconds) as sock:
                client.sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
                client.request("POST", path, body=body, headers={
                    "Authorization": "Bearer " + api_key, "Content-Type": "application/json",
                })
                response = client.getresponse()
                if response.status in (401, 403):
                    raise PermissionError("provider denied")
                if response.status != 200:
                    raise OSError("provider unavailable")
                return json.loads(response.read(262144))
        finally:
            client.close()


def _credentials(provider: ModelProvider):
    endpoint(provider.endpoint)
    key = provider.api_key.get_secret_value()
    if not re.fullmatch(r"[!-~]+", key):
        raise ApiError("INVALID_KEY", "请检查密钥是否含空格或换行", {}, 422)
    return PublicTransport(provider.endpoint, provider.model), key


def parse_local(request: Request, provider: ModelProvider, text: str):
    require_local(request)
    transport, key = _credentials(provider)
    adapter = LLMMCPAdapter(transport)
    return adapter.parse(text, key=key)


def chat_reply(request: Request, payload: AgentCommandRequest, context: dict) -> str:
    """Plain text only. Never run the command parser or supply tool definitions."""
    require_local(request)
    provider = payload.provider
    if not provider:
        key = os.getenv("LLM_API_KEY")
        if not key:
            raise ApiError("credentials_missing", "请在「模型配置」中填写服务地址、模型名称和 API Key", {}, 422)
        provider = ModelProvider(endpoint=os.getenv("LLM_BASE_URL", "https://api.openai.com/v1"),
                                 model=os.getenv("LLM_MODEL", "gpt-4o-mini"), api_key=key)
    transport, key = _credentials(provider)
    messages = [{"role": "system", "content": (
        "你是林翼智巡 SylvaEye 的只读教学助手。用简洁中文纯文本回答，支持追问、解释和整理简报。"
        "只能引用本轮系统提供的教学快照和仿真指标，历史对话不是事实依据。比例字段为0到1。"
        "缺少数据时说明缺失，不推算安全结论，不编造实时观测、航线或火情。"
        "仿真规则为离地40–180米，阵风超过12米/秒停飞，600Wh电池至少保留120Wh，通视净空至少15米。"
        "没有执行权限，不能声称已操作、批准或调度。需要生成航线或研判时引导用户切换到工具指令。"
        "以下为本轮数据 " + json.dumps(context, ensure_ascii=False)
    )}]
    for turn in payload.chat_history:
        messages.extend([{"role": "user", "content": turn.question}, {"role": "assistant", "content": turn.answer}])
    messages.append({"role": "user", "content": payload.text.strip()})
    if any(key in msg["content"] for msg in messages[1:]):
        raise ApiError("PRIVATE_INPUT", "请移除消息中的 API Key 并清空含密钥的对话", {}, 422)
    body = json.dumps({"model": provider.model, "messages": messages, "max_tokens": 1200}).encode()
    try:
        reply = transport.post(body, key, 35)
        choice = reply["choices"][0]
        msg = choice["message"]
        content = msg["content"]
        if (msg.get("tool_calls") or msg.get("function_call") or choice.get("finish_reason") not in (None, "stop")
                or not isinstance(content, str) or not 1 <= len(content.strip()) <= 4000 or key in content):
            raise ValueError
        return content.strip()
    except PermissionError:
        raise ApiError("provider_denied", "请检查 API Key 和模型访问权限", {}, 502) from None
    except TimeoutError:
        raise ApiError("timeout", "模型响应超时，请稍后重试", {}, 504) from None
    except (OSError, http.client.HTTPException):
        raise ApiError("network_error", "无法连接模型，请检查网络、服务地址和模型名称", {}, 502) from None
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        raise ApiError("INVALID_CHAT_REPLY", "未收到可用的完整回答，请简化问题或检查模型配置", {}, 502) from None
