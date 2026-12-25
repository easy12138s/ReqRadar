"""ReqRadar 基准评测协议、评分与运行器。"""

from reqradar.evaluation.protocol import (
    GOLD_LAYERS,
    TASK_CATEGORIES,
    score_output,
    validate_output_schema,
)
from reqradar.evaluation.runner import (
    ApiEvaluationClient,
    run_experiment,
    run_one,
)

__all__ = [
    "GOLD_LAYERS",
    "TASK_CATEGORIES",
    "ApiEvaluationClient",
    "run_experiment",
    "run_one",
    "score_output",
    "validate_output_schema",
]
