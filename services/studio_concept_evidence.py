"""Associate only authenticated, persisted rule evidence with a concept, not course completion."""
import math

def concept_task_ids(evidence: dict, name: str) -> list[str]:
    expected = {"正数": "正数", "负数": "负数", "零": "0"}.get(name)
    if expected is None:
        return []
    completed = set(evidence.get("completed_tasks") or [])
    result = []
    for assessment in evidence.get("assessment_results") or []:
        task_id = assessment.get("task_id", "")
        facts = assessment.get("evidence") or {}
        if not isinstance(facts,dict) or not isinstance(task_id,str):
            continue
        value = facts.get("value")
        if (assessment.get("result") != "correct" or assessment.get("evaluator_type") != "rule"
            or task_id not in completed or not task_id.startswith("graphic_")
            or facts.get("expected") != expected or facts.get("answer") != expected
            or isinstance(value, bool) or not isinstance(value, (int,float)) or not math.isfinite(value)):
            continue
        if (expected == "正数" and value > 0) or (expected == "负数" and value < 0) or (expected == "0" and value == 0):
            if task_id not in result:
                result.append(task_id)
    return result
