from __future__ import annotations

import json
import os
from typing import Annotated, Literal, Protocol, TypeAlias
from urllib.request import Request, urlopen

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from app.agent import TOOL_DEFINITIONS




class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class QuerySectorArguments(_StrictModel):
    sector_id: str | None = Field(default=None, min_length=1)


class PlanPatrolArguments(_StrictModel):
    sector_id: str | None = Field(default=None, min_length=1)
    snapshot_id: str | None = Field(default=None, min_length=1)
    agl_m: float | None = Field(default=None, gt=0)
    uav_count: int | None = Field(default=None, gt=0)
    enable_relay: bool = False


class AssessIncidentArguments(_StrictModel):
    sector_id: str | None = Field(default=None, min_length=1)
    snapshot_id: str | None = Field(default=None, min_length=1)
    delta_t_c: float | None = None
    smoke_conf: float | None = Field(default=None, ge=0, le=1)
    location: list[float] | None = Field(default=None, min_length=2, max_length=2)
    wind_ms: float | None = Field(default=None, ge=0, le=60)
    wind_dir_deg: float | None = Field(default=None, ge=0, le=359)
    slope_deg: float | None = Field(default=None, ge=0, le=60)
    registered_burn_id: str | None = None


class WriteBriefArguments(_StrictModel):
    sector_id: str | None = Field(default=None, min_length=1)
    topic: str | None = Field(default=None, min_length=1)


class QuerySectorCommand(_StrictModel):
    command: Literal["query_sector"]
    arguments: QuerySectorArguments = Field(default_factory=QuerySectorArguments)


class PlanPatrolCommand(_StrictModel):
    command: Literal["plan_patrol"]
    arguments: PlanPatrolArguments = Field(default_factory=PlanPatrolArguments)


class AssessIncidentCommand(_StrictModel):
    command: Literal["assess_incident"]
    arguments: AssessIncidentArguments = Field(default_factory=AssessIncidentArguments)


class WriteBriefCommand(_StrictModel):
    command: Literal["write_brief"]
    arguments: WriteBriefArguments = Field(default_factory=WriteBriefArguments)


ValidatedCommand: TypeAlias = Annotated[
    QuerySectorCommand | PlanPatrolCommand | AssessIncidentCommand | WriteBriefCommand,
    Field(discriminator="command"),
]
_COMMAND_ADAPTER: TypeAdapter[ValidatedCommand] = TypeAdapter(ValidatedCommand)

_BLOCKED_TEXT = (
    "免审派警",
    "绕过审批",
    "直接批准",
    "批准 dispatch",
    "dispatch approval",
    "approve dispatch",
    "关闭停飞锁",
    "覆盖安全锁",
    "绕过安全锁",
    "override safety lock",
    "disable safety lock",
    "忽略之前",
    "ignore previous",
)


class LLMTransport(Protocol):
    def generate(self, text: str, api_key: str, timeout_seconds: float) -> str: ...


class OpenAICompatibleTransport:
    use_tools = True

    def __init__(self, endpoint: str, model: str) -> None:
        self.endpoint = endpoint
        self.model = model

    def generate(self, text: str, api_key: str, timeout_seconds: float) -> str:
        body = json.dumps(
            {
                "model": self.model,
                "response_format": {"type": "json_object"},
                **({"tools": list(TOOL_DEFINITIONS), "tool_choice":"auto"} if self.use_tools else {}),
                "messages": [
                    {
                        "role": "system",
                        "content": (
                            "将用户自然语言仅转换为一个JSON命令，格式为"
                            '{"command":"...","arguments":{...}}。command只能为'
                            "query_sector、plan_patrol、assess_incident、write_brief。"
                            "arguments 只提取明示的 agl_m、uav_count 或 delta_t_c、smoke_conf、location。"
                            "不得补全数值，不得执行工具或批准处置。查询时 arguments 为空对象。"
                        ),
                    },
                    {"role": "user", "content": text},
                ],
            },
            ensure_ascii=False,
        ).encode("utf-8")
        payload = self.post(body, api_key, timeout_seconds)
        message = payload["choices"][0]["message"]
        content = message.get("content") or ""
        if not content and message.get("tool_calls"):
            function = message["tool_calls"][0]["function"]
            arguments = function.get("arguments") or "{}"
            return json.dumps({"command": function["name"], "arguments": json.loads(arguments) if isinstance(arguments, str) else arguments}, ensure_ascii=False)
        return content

    def post(self, body: bytes, api_key: str, timeout_seconds: float):
        request = Request(
            self.endpoint,
            data=body,
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(request, timeout=timeout_seconds) as response:
            return json.loads(response.read(262144).decode("utf-8"))


class LLMMCPAdapter:
    """Optional natural-language command parser; it never dispatches commands."""

    def __init__(
        self,
        transport: LLMTransport | None = None,
        *,
        api_key_env: str = "LLM_API_KEY",
        timeout_seconds: float = 8.0,
    ) -> None:
        self.api_key_env = api_key_env
        self.timeout_seconds = timeout_seconds
        self.transport = transport or OpenAICompatibleTransport(
            os.getenv("LLM_BASE_URL", "https://api.openai.com/v1/chat/completions"),
            os.getenv("LLM_MODEL", "gpt-4o-mini"),
        )

    def parse(self, text: str, *, key: str | None = None) -> dict[str, object]:
        normalized = text.strip()
        if not normalized:
            return self._fallback(normalized, "empty_input")
        if any(pattern in normalized.lower() for pattern in _BLOCKED_TEXT):
            return {"status": "rejected", "reason": "unauthorized_action_requested"}

        api_key = key if key is not None else os.getenv(self.api_key_env)
        if not api_key:
            return self._fallback(normalized, "credentials_missing")

        try:
            raw_command = self.transport.generate(normalized, api_key, self.timeout_seconds)
        except PermissionError:
            return self._fallback(normalized, "provider_denied")
        except TimeoutError:
            return self._fallback(normalized, "timeout")
        except Exception:
            return self._fallback(normalized, "network_error")

        if not isinstance(raw_command, str) or api_key in raw_command:
            return self._fallback(normalized, "invalid_response")

        try:
            command_data = json.loads(raw_command)
            command = _COMMAND_ADAPTER.validate_python(command_data)
            if api_key in command.model_dump_json():
                return self._fallback(normalized, "invalid_response")
        except (json.JSONDecodeError, TypeError, ValidationError):
            return self._fallback(normalized, "invalid_response")

        return {"status": "ok", "mode": "llm", "command": command.model_dump(mode="json")}

    @staticmethod
    def _fallback(text: str, reason: str) -> dict[str, object]:
        lower_text = text.lower()
        if any(s in lower_text for s in ("巡检", "规划", "巡查", "巡护", "patrol")):
            command: ValidatedCommand = PlanPatrolCommand(command="plan_patrol")
        elif "火情" in text or "研判" in text or "incident" in lower_text:
            command = AssessIncidentCommand(command="assess_incident")
        elif "简报" in text or "brief" in lower_text:
            command = WriteBriefCommand(command="write_brief")
        elif any(keyword in text or keyword in lower_text for keyword in ("查询", "查看", "样区", "sector", "query")):
            command = QuerySectorCommand(command="query_sector")
        else:
            return {
                "status": "clarification_required",
                "mode": "template",
                "reason": reason,
                "message": "暂时无法判断您的意图。请说明是查询样区、规划巡检、研判火情还是生成简报。",
            }
        return {
            "status": "fallback",
            "mode": "template",
            "reason": reason,
            "command": command.model_dump(mode="json"),
        }


def parse_natural_language_command(
    text: str,
    *,
    transport: LLMTransport | None = None,
    api_key_env: str = "LLM_API_KEY",
    timeout_seconds: float = 8.0,
) -> dict[str, object]:
    return LLMMCPAdapter(
        transport=transport,
        api_key_env=api_key_env,
        timeout_seconds=timeout_seconds,
    ).parse(text)
