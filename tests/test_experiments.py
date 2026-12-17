import csv
import io

from fastapi.testclient import TestClient

from app.schemas import AIAnalysis
from app.services.gemini import AnalysisRequest, GeminiAnalysisError


def case_payload(position: int, expected_score: int = 8) -> dict[str, object]:
    return {
        "title": f"Пример {position}",
        "role": "Аналитик",
        "interview_question": "Расскажите о результате",
        "answer": f"Ответ кандидата {position} с конкретным результатом.",
        "expected_score": expected_score,
    }


def experiment_payload(scores: list[int] | None = None) -> dict[str, object]:
    expected = scores or [8] * 10
    return {
        "cases": [case_payload(index, score) for index, score in enumerate(expected, 1)],
        "baseline_minutes_per_case": 3,
        "human_review_minutes_per_case": 1,
        "hourly_cost_rub": 1_200,
    }


def test_experiment_page_and_navigation(client: TestClient) -> None:
    page = client.get("/experiments")
    assert page.status_code == 200
    assert "10 примеров" in page.text
    assert "Gemini" in page.text
    assert "против ручной оценки" in page.text
    assert 'href="/experiments"' in client.get("/").text


def test_run_persists_metrics_history_and_csv(client: TestClient) -> None:
    response = client.post(
        "/api/experiments",
        json=experiment_payload([8, 7, 9, 6, 10, 5, 8, 7, 9, 4]),
    )
    assert response.status_code == 201
    result = response.json()
    assert result["status"] == "completed"
    assert result["completed_count"] == 10
    assert result["exact_match_rate"] == 0.2
    assert result["within_one_rate"] == 0.6
    assert result["mean_absolute_error"] == 1.5
    assert result["estimated_savings_rub"] > 0
    assert len(result["cases"]) == 10

    stored = client.get(f"/api/experiments/{result['public_id']}")
    assert stored.status_code == 200
    assert stored.json()["cases"][0]["actual_score"] == 8
    assert result["public_id"] in client.get("/experiments").text

    exported = client.get(f"/api/experiments/{result['public_id']}/csv")
    assert exported.status_code == 200
    assert exported.content.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(io.StringIO(exported.content.decode("utf-8-sig"))))
    assert len(rows) == 11
    assert rows[0][5:8] == ["Эталон", "AI-оценка", "Абсолютная ошибка"]
    assert rows[0][-1] == "Провайдер и модель"
    assert rows[1][-1].startswith("Gemini:")


def test_experiment_requires_exactly_ten_cases(client: TestClient) -> None:
    payload = experiment_payload()
    payload["cases"] = payload["cases"][:9]  # type: ignore[index]
    response = client.post("/api/experiments", json=payload)
    assert response.status_code == 422


def test_experiment_rejects_missing_gemini(client: TestClient) -> None:
    client.app.state.analysis_service.is_configured = False
    response = client.post("/api/experiments", json=experiment_payload())
    assert response.status_code == 503
    assert "Gemini API key" in response.json()["detail"]


class FailingAnalysisService:
    is_configured = True

    def analyze(self, request: AnalysisRequest) -> AIAnalysis:
        raise GeminiAnalysisError("Квота Gemini исчерпана или превышен лимит запросов.")

    def validate_api_key(self, api_key: str) -> None:
        return None

    def chat(self, request: object) -> str:
        return ""


def test_failed_provider_run_is_saved_without_mock_results(client: TestClient) -> None:
    client.app.state.analysis_service = FailingAnalysisService()
    response = client.post("/api/experiments", json=experiment_payload())
    assert response.status_code == 201
    result = response.json()
    assert result["status"] == "failed"
    assert result["completed_count"] == 0
    assert result["exact_match_rate"] is None
    assert result["estimated_savings_rub"] is None
    assert all(case["actual_score"] is None for case in result["cases"])
    assert "Квота" in result["error_message"]


def test_csv_neutralizes_spreadsheet_formulas(client: TestClient) -> None:
    payload = experiment_payload()
    payload["cases"][0]["title"] = "=1+1"  # type: ignore[index]
    result = client.post("/api/experiments", json=payload).json()
    exported = client.get(f"/api/experiments/{result['public_id']}/csv")
    rows = list(csv.reader(io.StringIO(exported.content.decode("utf-8-sig"))))
    assert rows[1][1] == "'=1+1"
