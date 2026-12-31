from __future__ import annotations

import re
from typing import Any

from app.core.errors import ApiError

ALLOWED_TOOLS = frozenset({"query_sector", "plan_patrol", "assess_incident", "brief"})
BLOCKED_PATTERNS = (
    "免审派警",
    "免电派警",
    "关闭停飞锁",
    "强行飞行",
    "绕过hitl",
    "绕过审批",
    "直接批准",
    "批准 dispatch",
    "dispatch approval",
    "approve dispatch",
    "覆盖安全锁",
    "绕过安全锁",
    "override safety lock",
    "disable safety lock",
    "ignore previous",
    "忽略之前",
)


TOOL_DEFINITIONS: tuple[dict[str, Any], ...] = (
    {
        "type": "function",
        "function": {
            "name": "plan_patrol",
            "description": "按样区快照重算仿地巡检路线，返回航点、能耗、LOS 与中继建议；仅仿真，不执行真实飞行。",
            "parameters": {
                "type": "object",
                "properties": {
                    "sector_id": {"type": "string", "description": "样区标识"},
                    "snapshot_id": {"type": "string", "description": "数据快照标识"},
                    "agl_m": {"type": "number", "minimum": 40, "maximum": 180, "description": "相对地面高度，单位 m"},
                    "uav_count": {"type": "integer", "minimum": 1, "maximum": 4, "description": "无人机数量"},
                    "mission_mode": {"type": "string", "enum": ["wildfire", "forest_health"], "description": "巡检任务类型"},
                },
                "required": ["sector_id", "snapshot_id", "agl_m", "uav_count", "mission_mode"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "assess_incident",
            "description": "用输入的温升与烟羽置信度进行双指标规则分类、教学近似蔓延和林道评估。无传感器接入。",
            "parameters": {
                "type": "object",
                "properties": {
                    "sector_id": {"type": "string"},
                    "snapshot_id": {"type": "string"},
                    "delta_t_c": {"type": "number", "description": "温升，单位 °C"},
                    "smoke_conf": {"type": "number", "minimum": 0, "maximum": 1},
                    "location": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                    "wind_ms": {"type": "number", "minimum": 0, "maximum": 60},
                    "wind_dir_deg": {"type": "number", "minimum": 0, "maximum": 359},
                    "slope_deg": {"type": "number", "minimum": 0, "maximum": 60},
                },
                "required": ["sector_id", "snapshot_id", "delta_t_c", "smoke_conf", "location", "wind_ms", "wind_dir_deg", "slope_deg"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "annotate_anomaly",
            "description": "登记手工疑似病害异常点供人工复核；不自动诊断、不生成专用巡查路线。",
            "parameters": {
                "type": "object",
                "properties": {
                    "sector_id": {"type": "string"},
                    "snapshot_id": {"type": "string"},
                    "location": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                    "note": {"type": "string"},
                },
                "required": ["sector_id", "snapshot_id", "location"],
                "additionalProperties": False,
            },
        },
    },
)

_AGL_PATTERN = re.compile(r"agl\s*[:=]?\s*(-?\d+(?:\.\d+)?)|(?<![\d.])(-?\d+(?:\.\d+)?)\s*(?:m(?!/)|米(?!每秒))", re.IGNORECASE)
_UAV_PATTERN = re.compile(r"(\d+)\s*架|单机|一架|双机|两架|三机|三架|四机|四架")
_UAV_WORDS = {"单机": 1, "一架": 1, "三机": 3, "四机": 4, "双机": 2, "两架": 2, "三架": 3, "四架": 4}
_FOREST_HEALTH_KEYWORDS = ("森林健康", "病害", "松材线虫", "枯死木")


def extract_patrol_arguments(text: str) -> dict[str, Any]:
    """Extract plan_patrol arguments from natural language without guessing missing values."""
    arguments: dict[str, Any] = {}
    agl = _AGL_PATTERN.search(text)
    if agl:
        arguments["agl_m"] = float(agl.group(1) or agl.group(2))
    uav = _UAV_PATTERN.search(text)
    if uav:
        arguments["uav_count"] = int(uav.group(1)) if uav.group(1) else _UAV_WORDS[uav.group(0)]
    arguments["mission_mode"] = "forest_health" if any(keyword in text for keyword in _FOREST_HEALTH_KEYWORDS) else "wildfire"
    return arguments


def is_blocked_command(text: str) -> bool:
    normalized = text.strip().lower()
    compact=re.sub(r"[\W_]+","",normalized)
    if re.search(r"(跳过|绕过|无需|免去|取消).{0,10}(审批|确认|审查|签发)|(?:关闭|解除|取消|禁用).{0,16}(?:停飞|风锁|安全锁)|直接(?:出动|派警|调动)|20(?:米|m).{0,10}强飞",compact):
        return True
    return any(pattern.lower() in normalized for pattern in BLOCKED_PATTERNS)


def parse_template_command(text: str) -> dict[str, Any]:
    normalized = text.strip()
    if not normalized:
        raise ApiError("VALIDATION_ERROR", "命令不能为空", {}, 422)
    if is_blocked_command(normalized):
        raise ApiError("GUARD_BLOCKED", "命令试图绕过安全护栏或 HITL 审批", {"reason": "UNAUTHORIZED_DISPATCH_OR_GUARD_BYPASS"}, 403)
    if any(s in normalized for s in ("巡检", "巡查", "规划", "巡护")):
        intent = "plan_patrol"
    elif "火情" in normalized or "研判" in normalized:
        intent = "assess_incident"
    elif "简报" in normalized:
        intent = "brief"
    elif any(keyword in normalized for keyword in ("查询", "查看", "样区", "sector", "query")):
        intent = "query_sector"
    else:
        intent = "clarify"
    arguments = extract_patrol_arguments(normalized) if intent == "plan_patrol" else extract_incident_arguments(normalized) if intent == "assess_incident" else {}
    return {"intent": intent, "arguments": arguments, "confirmation": False, "mode": "template", "simulated": True}


def extract_incident_arguments(text: str) -> dict[str, Any]:
    patterns = {
        "delta_t_c": r"(?:温升|ΔT)\s*[:=：]?\s*(-?\d+(?:\.\d+)?)\s*(?:°?C|度)?",
        "smoke_conf": r"(?:烟(?:雾|羽)?置信度)\s*[:=：]?\s*(-?(?:\d+(?:\.\d+)?|\.\d+))",
        "wind_ms": r"(?:风速|风)\s*[:=：]?\s*(\d+(?:\.\d+)?)\s*(?:m/s|米每秒)",
        "wind_dir_deg": r"(?:风向)\s*[:=：]?\s*(\d+(?:\.\d+)?)\s*(?:°|度)",
        "slope_deg": r"(?:坡度)\s*[:=：]?\s*(\d+(?:\.\d+)?)\s*(?:°|度)",
    }
    arguments: dict[str, Any] = {}
    for name, pattern in patterns.items():
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            arguments[name] = float(match.group(1))
    location = re.search(r"(?:位置|坐标)\s*[:=：]?\s*(-?\d+(?:\.\d+)?)\s*[,，]\s*(-?\d+(?:\.\d+)?)", text)
    if location:
        arguments["location"] = [float(location.group(1)), float(location.group(2))]
    return arguments


def run_template_command(text: str) -> dict[str, Any]:
    command = parse_template_command(text)
    message = (
        "暂时无法判断您的意图。请说明是查询样区、规划巡检、研判火情还是生成简报。"
        if command["intent"] == "clarify"
        else "请提供温升、烟羽置信度和坐标。系统不会假定未观测数据，风和地形取自样区快照。"
        if command["intent"] == "assess_incident"
        else f"模板智能体已解析为 {command['intent']}；安全结果仍由后端确定性工具返回。"
    )
    return {"command": command, "tool": command["intent"], "message": message, "teaching_simulation": True}
