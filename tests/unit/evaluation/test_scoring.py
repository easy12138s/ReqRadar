"""评测协议、评分与运行器测试。"""

from __future__ import annotations

import pytest

from reqradar.evaluation.protocol import score_output, validate_output_schema
from reqradar.evaluation.runner import run_experiment, run_one


def _task() -> dict:
    return {
        "id": "task-1",
        "task_key": "T-1",
        "gold_items": [
            {
                "item_id": "g1",
                "layer": "direct_code",
                "severity": "critical",
                "statement": "修改 ChargeViewSet 的结算保存逻辑",
                "match_keys": {"symbol": "ChargeViewSet", "file": "charge/views.py"},
            },
            {
                "item_id": "g2",
                "layer": "business_rule",
                "severity": "major",
                "statement": "退费必须整单退费并调用 2208 撤销结算",
                "match_keys": {"requirement_id": "v2.20-医保三期/01-收费"},
            },
        ],
    }


def test_validate_output_schema_rejects_invalid_claims():
    errors = validate_output_schema({"claims": [{"layer": "bad", "statement": ""}]})
    assert any("layer" in err for err in errors)
    assert any("statement" in err for err in errors)


def test_score_output_matches_gold_and_computes_metrics():
    output = {
        "claims": [
            {
                "layer": "direct_code",
                "statement": "需要修改 ChargeViewSet 保存收费单关联医保结算记录",
                "confidence": "confirmed",
                "evidence": [{"file_path": "charge/views.py", "line": 12}],
            },
            {
                "layer": "business_rule",
                "statement": "退费必须整单退费并撤销医保结算",
                "confidence": "probable",
                "evidence": [{"source_uri": "v2.20-医保三期/01-收费"}],
            },
        ]
    }
    score = score_output(_task(), output)
    assert score["schema_valid"] is True
    assert score["recall"] == 1.0
    assert score["precision"] == 1.0
    assert score["severe_miss"] == 0.0
    assert score["false_confidence_rate"] == 0.0
    assert score["evidence_valid_rate"] == 1.0
    assert score["task_success"] == 1.0
    assert score["layer_recall"]["direct_code"] == 1.0


def test_score_output_detects_severe_miss_and_false_confidence():
    output = {
        "claims": [
            {
                "layer": "indirect_code",
                "statement": "修改了无关的库存服务",
                "confidence": "confirmed",
                "evidence": [],
            }
        ]
    }
    score = score_output(_task(), output)
    assert score["severe_miss"] == 1.0
    assert score["critical_missed"] == 1
    assert score["false_confidence_rate"] == 1.0
    assert score["task_success"] == 0.0


@pytest.mark.asyncio
async def test_run_experiment_interleaves_arms_and_repeats():
    async def subject(task, arm):
        return {
            "output": {
                "claims": [
                    {
                        "layer": "direct_code",
                        "statement": "ChargeViewSet",
                        "confidence": "confirmed",
                        "evidence": [{"file_path": "charge/views.py"}],
                    }
                ]
            },
            "tokens": 10 if arm == "C" else 5,
            "trace": {"arm": arm},
        }

    records = await run_experiment(
        [_task()], {"A": subject, "B": subject, "C": subject}, repeats=2
    )
    assert len(records) == 6
    assert {r["arm"] for r in records} == {"A", "B", "C"}
    assert sorted(r["repeat_index"] for r in records) == [1, 1, 1, 2, 2, 2]
    assert all(r["score"]["task_success"] == 1.0 for r in records)

    single = await run_one(_task(), "C", subject, repeat_index=1)
    assert single["task_id"] == "task-1"
