"""4.0 口播参数归一化（ADR-0128）。

纯标准库、零网络、零第三方依赖。唯一真源 =
    adapters/contracts/koubo_params_4_0.json

作用：把调用方传入的任意 4.0 参数组合，按 4.0 字段名 / 默认值 / 枚举
归一化成 scheduler._stage_params 的内部字段，并如实回显每项是否真生效。

输入形态（两种都支持，可混合）：
  1) 4.0 分组形态
     {"audio": {"speed":1.2, "emo":"高兴", "tts_type":"pro",
                "pause":{"pause1":0.25,"pause2":0.5}},
      "digital_human": {"batch_size":2},
      "clip": {"showTitle":true, "title1":"钩子", "pipW":320},
      "subtitle": {"subtitleOn":false, "subtitleStyle":{"color":"#FFFF00"}},
      "cover": {"titleKind":"四字"},
      "publish": {"platforms":["douyin"]}}
  2) 内部扁平字段
     {"tts_speed":1.2, "subtitle_on":false}

不做的事：不改界面、不换引擎、不删权重、不联网、不伪造 degraded=false。
4.0 源码未取证到 min/max 的数值参数，只做类型与有限数值校验，不硬限、不编造范围。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

CONTRACT = (Path(__file__).resolve().parents[1]
            / "contracts" / "koubo_params_4_0.json")

# 4.0 控件里以对象提交、我方 scheduler 用单个 dict 字段承接的参数
AGGREGATE = {
    "subtitle_style": "subtitleStyle",
    "cover_meta": "cover",
    "templateExtra": "templateExtra",
    "fx_style": "fxStyle",
    "cover_style": "cover_style",
}

# 严格枚举（4.0 源码已取证到完整集合）；云情感 10 项只取证到 8 项，不硬拒
STRICT_ENUMS = {
    "tts_type": ["direct", "pro"],
    "digital_human_type": ["sync", "pro"],
    "language_boost": ["auto", "Chinese", "Chinese,Yue"],
}

# title_kind 同时影响 title 与 cover 两个 stage 的缓存键（scheduler 823 / 940）
DUAL_STAGE = {"title_kind": ("title", "cover")}

_CACHE: Dict[str, dict] = {}


def _load() -> dict:
    return json.loads(CONTRACT.read_text(encoding="utf-8"))


def _items() -> List[dict]:
    """展平契约里所有可覆盖参数，补上 group / stage。"""
    c = _load()
    out = []
    for gname, g in (c.get("groups") or {}).items():
        gstage = g.get("stage") or ""
        for it in g.get("params") or []:
            d = dict(it)
            d["group"] = gname
            d["stage"] = it.get("stage") or gstage
            d["registered_only"] = bool(g.get("registered_only"))
            out.append(d)
    return out


def _index() -> dict:
    items = _items()
    by_group_field: Dict[str, List[dict]] = {}
    by_internal: Dict[str, List[dict]] = {}
    by_f4: Dict[str, List[dict]] = {}
    for it in items:
        f4 = str(it.get("field4") or "")
        # 分组内既可用 4.0 完整字段名，也可用末段名，还可用 maps_to
        tail = f4.rsplit(".", 1)[-1]
        for key in {f4, tail}:
            by_group_field.setdefault(key, []).append(it)
        if it.get("maps_to"):
            by_internal.setdefault(str(it["maps_to"]), []).append(it)
        by_f4.setdefault(f4, []).append(it)
    # 聚合控件的 4.0 别名（subtitleStyle / cover / templateExtra / fxStyle）
    # 契约里 field4 是点分子字段，需额外登记整对象入口
    for internal, alias in AGGREGATE.items():
        for it in items:
            if it.get("maps_to") == internal:
                by_group_field.setdefault(alias, []).append(it)
                break
    return {"items": items, "group_field": by_group_field,
            "internal": by_internal, "f4": by_f4,
            "groups": list((_load().get("groups") or {}).keys())}


_IDX: Optional[dict] = None


def _idx() -> dict:
    global _IDX
    if _IDX is None:
        _IDX = _index()
    return _IDX


def _coerce(it: dict, value: Any) -> Any:
    """按契约默认值类型做最小转换；不做 4.0 未取证的范围硬限。"""
    default = it.get("default")
    if isinstance(default, bool):
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "yes", "on")
        return bool(value)
    if isinstance(default, (int, float)) and not isinstance(default, bool):
        try:
            v = float(value)
        except (TypeError, ValueError):
            return None
        if v != v or v in (float("inf"), float("-inf")):
            return None
        # 仅倍率类（4.0 speed/vol）拒绝非正与明显离谱；像素/坐标/百分比/
        # 停顿秒不设上限，绝不编造 4.0 未取证的 min/max
        if it.get("kind") == "ratio" and (v <= 0 or v > 10):
            return None
        return int(v) if isinstance(default, int) and v == int(v) else v
    if isinstance(default, (dict, list)):
        return value if isinstance(value, type(default)) else None
    return value if isinstance(value, str) else str(value)


def _enum_check(it: dict, value: Any, warnings: List[str]) -> None:
    key = it.get("enum")
    if not key:
        return
    # 4.0 源码已取证到完整集合的枚举：硬拒，不让非法值透传到引擎
    if key in STRICT_ENUMS and value not in STRICT_ENUMS[key]:
        raise ValueError(f"{it.get('field4')} 必须是 {STRICT_ENUMS[key]}，收到 {value!r}")
    c = _load()
    allowed = (c.get("enums") or {}).get(key)
    if isinstance(allowed, list) and value not in allowed:
        warnings.append(
            f"{it.get('field4')}={value!r} 不在 4.0 枚举 {key} 已取证集合内，"
            f"如实透传、不硬拒（4.0 云情感等集合未全量取证）")


def normalize(override: Optional[dict]) -> dict:
    """归一化任意 4.0 参数组合。

    返回 {by_stage, applied, rejected, warnings}；绝不抛异常中断主链路。
    """
    empty = {"by_stage": {}, "applied": [], "rejected": [], "warnings": []}
    if not override or not isinstance(override, dict):
        return empty
    key = json.dumps(override, ensure_ascii=False, sort_keys=True, default=str)
    if key in _CACHE:
        return _CACHE[key]

    idx = _idx()
    by_stage: Dict[str, Dict[str, Any]] = {}
    applied: List[dict] = []
    rejected: List[dict] = []
    warnings: List[str] = []

    def _accept(it: dict, value: Any, src: str) -> None:
        try:
            _enum_check(it, value, warnings)
        except ValueError as e:
            rejected.append({"from": src, "field4": it.get("field4"),
                             "reason": str(e)})
            return
        to = str(it.get("maps_to") or "")
        if not to:
            rejected.append({"from": src, "field4": it.get("field4"),
                             "reason": "契约未登记 maps_to（仅登记、不接线）"})
            return
        stage = str(it.get("stage") or "")
        if it.get("registered_only"):
            rejected.append({"from": src, "field4": it.get("field4"),
                             "reason": "4.0 云通道只登记不启用（ADR-0124 第 2 条客户自配）"})
            return
        # 聚合字段（subtitle_style / cover_meta / ...）原样保留 dict，
        # 不走标量 coerce，否则会被转成字符串
        if to in AGGREGATE:
            coerced = value
        else:
            coerced = _coerce(it, value)
            if coerced is None and not isinstance(it.get("default"), (dict, list)):
                rejected.append({"from": src, "field4": it.get("field4"),
                                 "reason": "数值非法（非有限或倍率离谱），未编造 4.0 范围"})
                return

        targets = DUAL_STAGE.get(to, (stage,))
        for st in targets:
            slot = by_stage.setdefault(st, {})
            if to in AGGREGATE and isinstance(coerced, dict):
                cur = slot.get(to)
                slot[to] = {**(cur if isinstance(cur, dict) else {}), **coerced}
            else:
                slot[to] = coerced
        applied.append({"from": src, "group": it.get("group"),
                        "field4": it.get("field4"), "maps_to": to,
                        "stage": "+".join(targets), "value": coerced,
                        "effect": it.get("effect"),
                        "note": it.get("note") or ""})

    def _match(group: Optional[str], k: str) -> Optional[dict]:
        """按 4.0 字段名 / 末段名 / 内部字段名找契约项，优先本组。"""
        pools = []
        if group:
            pools.append([x for x in idx["group_field"].get(k, [])
                          if x["group"] == group])
        pools.append(idx["internal"].get(k, []))
        pools.append(idx["group_field"].get(k, []))
        for pool in pools:
            if pool:
                return pool[0]
        return None

    for top_k, top_v in override.items():
        # 1) 分组形态
        if top_k in idx["groups"] and isinstance(top_v, dict):
            g = top_k
            for k, v in top_v.items():
                # 嵌套 pause / subtitleStyle / cover 对象
                if k == "pause" and isinstance(v, dict):
                    for pk, pv in v.items():
                        it = _match(g, f"pause.{pk}") or _match(g, pk)
                        if it:
                            _accept(it, pv, f"{g}.pause.{pk}")
                        else:
                            rejected.append({"from": f"{g}.pause.{pk}",
                                             "reason": "4.0 契约无此参数"})
                    continue
                if k in ("subtitleStyle", "style") and isinstance(v, dict):
                    it = _match(g, "subtitleStyle")
                    if it:
                        _accept(it, v, f"{g}.{k}")
                    else:
                        rejected.append({"from": f"{g}.{k}",
                                         "reason": "4.0 契约无此参数"})
                    continue
                # 完整点分字段名（如 subtitleStyle.color / cover.title1）
                it = _match(g, k)
                if not it:
                    rejected.append({"from": f"{g}.{k}",
                                     "reason": "4.0 契约无此参数（不自创字段）"})
                    continue
                # cover 组的 template/bgSource/customBg 合并进 cover_meta
                if it.get("maps_to") == "cover_meta" and not isinstance(v, dict):
                    v = {k.split(".")[-1]: v}
                _accept(it, v, f"{g}.{k}")
            continue
        # 2) 顶层：完整 4.0 字段名或内部字段名
        it = _match(None, top_k)
        if it:
            _accept(it, top_v, top_k)
        else:
            rejected.append({"from": top_k,
                             "reason": "4.0 契约无此参数（不自创字段）"})

    result = {"by_stage": by_stage, "applied": applied,
              "rejected": rejected, "warnings": warnings}
    _CACHE[key] = result
    return result


def apply_to_stage(stage: str, params: dict,
                   override: Optional[dict]) -> dict:
    """把归一化结果覆盖进 scheduler._stage_params 的返回值。

    覆盖字段自动进入 _input_hash（scheduler 959 行序列化全量 params），
    参数变化必然真重跑、不命中旧缓存。无覆盖时逐字返回原 params。
    """
    if not override:
        return params
    try:
        slot = normalize(override).get("by_stage", {}).get(stage)
    except Exception as e:
        # 契约不可读：如实登记错误并回落项目 meta，绝不冒充参数已生效
        return {**dict(params), "koubo_params_error": str(e)}
    out = dict(params)
    if slot:
        out.update(slot)
    return out


def describe() -> dict:
    """给验证脚本 / 交付说明读的契约摘要。"""
    c = _load()
    items = _items()
    return {"contract": c.get("contract"), "adr": c.get("adr"),
            "groups": list((c.get("groups") or {}).keys()),
            "param_count": len(items),
            "effect_counts": {
                e: sum(1 for i in items if i.get("effect") == e)
                for e in ("true", "partial", "none")},
            "enums": c.get("enums"), "pro_rules": c.get("pro_rules_4_0"),
            "constraints": c.get("constraints")}
