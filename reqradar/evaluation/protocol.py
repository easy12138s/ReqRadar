"""基准评测协议：任务分类、输出 Schema 与确定性评分口径。"""

from __future__ import annotations

from typing import Any

TASK_CATEGORIES: tuple[str, ...] = (
    "requirement_change",
    "bug_regression",
    "cross_module",
    "data_compat",
    "refactor",
    "high_risk_rule",
)

GOLD_LAYERS: tuple[str, ...] = (
    "direct_code",
    "indirect_code",
    "business_rule",
    "history_decision",
    "validation_scope",
)

SEVERITIES: tuple[str, ...] = ("critical", "major", "minor")
CLAIM_CONFIDENCES: tuple[str, ...] = ("confirmed", "probable", "speculative")


def validate_output_schema(output: dict[str, Any] | None) -> list[str]:
    """校验统一 Agent 输出 Schema；返回错误列表（空列表为合法）。"""
    if not isinstance(output, dict):
        return ["output 必须是对象"]
    errors: list[str] = []
    claims = output.get("claims")
    if not isinstance(claims, list):
        return ["output.claims 必须是数组"]
    for idx, claim in enumerate(claims):
        if not isinstance(claim, dict):
            errors.append(f"claims[{idx}] 必须是对象")
            continue
        layer = claim.get("layer")
        if layer not in GOLD_LAYERS:
            errors.append(f"claims[{idx}].layer 非法: {layer!r}")
        if not str(claim.get("statement") or "").strip():
            errors.append(f"claims[{idx}].statement 不能为空")
        confidence = claim.get("confidence")
        if confidence is not None and confidence not in CLAIM_CONFIDENCES:
            errors.append(f"claims[{idx}].confidence 非法: {confidence!r}")
        evidence = claim.get("evidence")
        if evidence is not None and not isinstance(evidence, list):
            errors.append(f"claims[{idx}].evidence 必须是数组")
    return errors


def _claim_text(claim: dict[str, Any]) -> str:
    parts = [
        str(claim.get("statement") or ""),
        str(claim.get("module") or ""),
        str(claim.get("file") or claim.get("file_path") or ""),
        str(claim.get("symbol") or ""),
        str(claim.get("target_id") or ""),
        str(claim.get("node_id") or ""),
        str(claim.get("requirement_id") or ""),
        str(claim.get("item_id") or ""),
    ]
    evidence = claim.get("evidence")
    if isinstance(evidence, list):
        for item in evidence:
            if isinstance(item, dict):
                parts.extend(
                    str(item.get(k) or "")
                    for k in ("file_path", "source_uri", "symbol", "raw_context_id", "excerpt")
                )
            else:
                parts.append(str(item))
    return " ".join(parts).lower()


def _claim_matches_gold(claim: dict[str, Any], gold: dict[str, Any]) -> bool:
    if claim.get("layer") != gold.get("layer"):
        return False
    match_keys = gold.get("match_keys") if isinstance(gold.get("match_keys"), dict) else {}
    text = _claim_text(claim)
    if match_keys:
        for _key, value in match_keys.items():
            if value in (None, ""):
                continue
            values = value if isinstance(value, list) else [value]
            for val in values:
                token = str(val).strip().lower()
                if not token:
                    continue
                if token in text:
                    return True
        # match_keys 存在但未命中任何值，不退回纯文本，避免泛化误判
        return False
    statement = str(gold.get("statement") or "").strip().lower()
    if statement:
        return statement in text
    gold_id = str(gold.get("item_id") or "").strip().lower()
    return bool(gold_id) and gold_id in text


def score_output(task: dict[str, Any], output: dict[str, Any]) -> dict[str, Any]:
    """按金标条目与统一输出计算确定性指标（题级 + 条目级原始计数）。"""
    schema_errors = validate_output_schema(output)
    claims = output.get("claims") if isinstance(output, dict) else []
    claims = claims if isinstance(claims, list) else []
    gold_items = task.get("gold_items") if isinstance(task.get("gold_items"), list) else []

    valid_claims = [c for c in claims if isinstance(c, dict)]
    matched_gold: set[int] = set()
    matched_claim_indices: set[int] = set()
    layer_gold: dict[str, int] = {}
    layer_hit: dict[str, int] = {}
    layer_claim: dict[str, int] = {}
    layer_matched_claims: dict[str, set[int]] = {}
    layer_claim_counts: dict[str, int] = {}

    for idx, gold in enumerate(gold_items):
        if not isinstance(gold, dict):
            continue
        layer = str(gold.get("layer") or "unknown")
        layer_gold[layer] = layer_gold.get(layer, 0) + 1
        for c_idx, claim in enumerate(valid_claims):
            if _claim_matches_gold(claim, gold):
                matched_gold.add(idx)
                matched_claim_indices.add(c_idx)
                layer_hit[layer] = layer_hit.get(layer, 0) + 1
                layer_matched_claims.setdefault(layer, set()).add(c_idx)
                break

    for c_idx, claim in enumerate(valid_claims):
        layer = str(claim.get("layer") or "unknown")
        layer_claim[layer] = layer_claim.get(layer, 0) + 1
        layer_claim_counts[layer] = layer_claim_counts.get(layer, 0) + 1

    critical_gold = [
        (idx, gold)
        for idx, gold in enumerate(gold_items)
        if isinstance(gold, dict) and gold.get("severity") == "critical"
    ]
    critical_missed = [idx for idx, _gold in critical_gold if idx not in matched_gold]
    gold_count = sum(layer_gold.values())
    recalled = len(matched_gold)
    precision = len(matched_claim_indices) / len(valid_claims) if valid_claims else 0.0
    recall = recalled / gold_count if gold_count else 0.0

    confirmed_claims = [c for c in valid_claims if c.get("confidence") == "confirmed"]
    confirmed_wrong = [
        c_idx
        for c_idx, claim in enumerate(valid_claims)
        if claim.get("confidence") == "confirmed" and c_idx not in matched_claim_indices
    ]
    false_confidence_rate = (
        len(confirmed_wrong) / len(confirmed_claims) if confirmed_claims else 0.0
    )

    claims_with_evidence = sum(
        1 for c in valid_claims if isinstance(c.get("evidence"), list) and len(c["evidence"]) > 0
    )
    evidence_valid_rate = claims_with_evidence / len(valid_claims) if valid_claims else 0.0

    layer_recall = {
        layer: round(layer_hit.get(layer, 0) / count, 6)
        for layer, count in layer_gold.items()
        if count
    }
    layer_precision = {
        layer: round(
            len(layer_matched_claims.get(layer, set())) / count, 6
        )
        for layer, count in layer_claim_counts.items()
        if count > 0
    }
    layer_counts = {
        layer: {
            "gold": layer_gold.get(layer, 0),
            "claims": layer_claim.get(layer, 0),
            "hit": layer_hit.get(layer, 0),
        }
        for layer in sorted(set(layer_gold) | set(layer_claim))
    }

    severe_miss = 1.0 if critical_missed else 0.0
    task_success = 1.0 if not critical_missed and not confirmed_wrong and not schema_errors else 0.0

    return {
        "schema_valid": not schema_errors,
        "schema_errors": schema_errors,
        "layer_recall": layer_recall,
        "layer_precision": layer_precision,
        "layer_counts": layer_counts,
        "recall": round(recall, 6),
        "precision": round(precision, 6),
        "severe_miss": severe_miss,
        "critical_missed": len(critical_missed),
        "false_confidence_rate": round(false_confidence_rate, 6),
        "evidence_valid_rate": round(evidence_valid_rate, 6),
        "task_success": task_success,
        "claims_total": len(valid_claims),
        "gold_total": gold_count,
    }
