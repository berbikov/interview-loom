from dataclasses import dataclass
from time import perf_counter

from app.schemas import ExperimentCaseInput
from app.services.gemini import AnalysisRequest, AnalysisServiceProtocol


@dataclass(frozen=True, slots=True)
class CaseResult:
    actual_score: int | None
    summary: str | None
    latency_ms: int
    error_message: str | None


def evaluate_case(
    case: ExperimentCaseInput,
    analysis_service: AnalysisServiceProtocol,
) -> CaseResult:
    started = perf_counter()
    try:
        analysis = analysis_service.analyze(
            AnalysisRequest(
                transcript=case.answer,
                role=case.role,
                interview_question=case.interview_question,
                job_description=None,
            )
        )
    except Exception as error:
        latency_ms = round((perf_counter() - started) * 1_000)
        return CaseResult(None, None, latency_ms, str(error))
    latency_ms = round((perf_counter() - started) * 1_000)
    score_on_ten_point_scale = max(1, min(10, round(analysis.overall_score / 10)))
    return CaseResult(
        actual_score=score_on_ten_point_scale,
        summary=analysis.summary,
        latency_ms=latency_ms,
        error_message=None,
    )


def calculate_metrics(
    expected_and_actual: list[tuple[int, int]],
) -> tuple[float | None, float | None, float | None]:
    if not expected_and_actual:
        return None, None, None
    errors = [abs(expected - actual) for expected, actual in expected_and_actual]
    count = len(errors)
    return (
        sum(error == 0 for error in errors) / count,
        sum(error <= 1 for error in errors) / count,
        sum(errors) / count,
    )
