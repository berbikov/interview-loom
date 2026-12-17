import httpx
from fastapi.testclient import TestClient

from app.config import Settings
from app.schemas import AIAnalysis
from app.services.gemini import AnalysisRequest
from app.services.gigachat import GigaChatAnalysisService
from tests.conftest import StubSecretStore


def analysis_payload() -> dict[str, object]:
    return AIAnalysis(
        overall_score=80,
        criteria={
            "structure": 80,
            "specificity": 80,
            "relevance": 80,
            "clarity": 80,
            "confidence": 80,
        },
        summary="Проверенный ответ.",
        strengths=["Есть результат"],
        weaknesses=["Можно короче"],
        filler_words=[],
        recommendations=["Сохранить структуру"],
        improved_answer="Улучшенный ответ.",
        follow_up_question="Как измеряли результат?",
    ).model_dump()


def test_gigachat_uses_oauth_and_validates_structured_response(
    tmp_path, monkeypatch
) -> None:
    store = StubSecretStore()
    store.gigachat_credentials = "encoded-credentials"
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'unused.db'}",
        upload_dir=tmp_path / "uploads",
    )
    calls: list[str] = []

    def fake_post(url: str, **kwargs: object) -> httpx.Response:
        request = httpx.Request("POST", url)
        calls.append(url)
        if url.endswith("/oauth"):
            return httpx.Response(
                200,
                request=request,
                json={"access_token": "access-token", "expires_at": 4_102_444_800_000},
            )
        return httpx.Response(
            200,
            request=request,
            json={
                "model": "GigaChat",
                "choices": [
                    {
                        "message": {
                            "content": AIAnalysis.model_validate(
                                analysis_payload()
                            ).model_dump_json()
                        }
                    }
                ],
            },
        )

    monkeypatch.setattr("app.services.gigachat.httpx.post", fake_post)
    service = GigaChatAnalysisService(settings, store)
    result = service.analyze(
        AnalysisRequest("Ответ", "Аналитик", "Расскажите о результате", None)
    )

    assert result.overall_score == 80
    assert calls == [
        "https://ngw.devices.sberbank.ru:9443/api/v2/oauth",
        "https://api.giga.chat/v1/chat/completions",
    ]


def test_gigachat_can_be_selected_for_experiment(
    client: TestClient,
    secret_store: StubSecretStore,
    monkeypatch,
) -> None:
    secret_store.gigachat_credentials = "encoded-credentials"
    monkeypatch.setattr(
        GigaChatAnalysisService,
        "analyze",
        lambda self, request: AIAnalysis.model_validate(analysis_payload()),
    )
    payload = {
        "provider": "gigachat",
        "cases": [
            {
                "title": f"Пример {index}",
                "role": "Аналитик",
                "interview_question": "Расскажите о результате",
                "answer": "Получил измеримый результат.",
                "expected_score": 8,
            }
            for index in range(1, 11)
        ],
    }

    response = client.post("/api/experiments", json=payload)

    assert response.status_code == 201
    assert response.json()["model_name"].startswith("GigaChat:")
    assert response.json()["completed_count"] == 10
