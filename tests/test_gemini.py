from pathlib import Path

import pytest
from google.genai import errors, types

from app.config import Settings
from app.schemas import AIAnalysis
from app.services.gemini import (
    AnalysisRequest,
    GeminiAnalysisService,
    GeminiClient,
    GeminiConfigurationError,
    GoogleGeminiClient,
    InterviewChatRequest,
    user_message_for_gemini_error,
)
from app.services.secret_store import EnvironmentSecretStore

ANALYSIS_REQUEST = AnalysisRequest(
    transcript="Я отвечал за запуск эксперимента и работу команды.",
    role="Product Manager",
    interview_question="Расскажите о сложном проекте.",
    job_description="Развитие B2B-продукта.",
)


class StubGeminiClient:
    def __init__(self) -> None:
        self.requests: list[AnalysisRequest] = []
        self.validation_calls = 0

    def validate_access(self) -> None:
        self.validation_calls += 1

    def generate_analysis(self, request: AnalysisRequest) -> AIAnalysis:
        self.requests.append(request)
        return AIAnalysis(
            overall_score=7,
            structure_score=7,
            clarity_score=8,
            specificity_score=6,
            summary="Содержательный ответ.",
            strengths=["Понятна роль кандидата"],
            weaknesses=["Мало чисел"],
            filler_words=[],
            recommendations=["Добавить измеримый результат"],
            improved_answer="Я организовал эксперимент и повысил ключевую метрику.",
            follow_up_question="Какой результат дал эксперимент?",
        )

    def generate_chat_reply(self, request: InterviewChatRequest) -> str:
        return f"Разбор вопроса: {request.question}"


def build_settings(tmp_path: Path, api_key: str | None) -> Settings:
    return Settings(
        database_url=f"sqlite:///{tmp_path / 'unused.db'}",
        upload_dir=tmp_path / "uploads",
        gemini_api_key=api_key,
    )


def test_missing_gemini_api_key_is_handled_without_client_call(tmp_path: Path) -> None:
    factory_calls = 0

    def factory(api_key: str, settings: Settings) -> GeminiClient:
        nonlocal factory_calls
        factory_calls += 1
        return StubGeminiClient()

    service = GeminiAnalysisService(
        settings=(settings := build_settings(tmp_path, None)),
        secret_store=EnvironmentSecretStore(settings),
        client_factory=factory,
    )

    assert service.is_configured is False
    with pytest.raises(GeminiConfigurationError, match="Добавьте Gemini API key"):
        service.analyze(ANALYSIS_REQUEST)
    assert factory_calls == 0


def test_gemini_service_uses_key_and_returns_validated_analysis(tmp_path: Path) -> None:
    client = StubGeminiClient()
    received_api_keys: list[str] = []

    def factory(api_key: str, settings: Settings) -> GeminiClient:
        received_api_keys.append(api_key)
        return client

    service = GeminiAnalysisService(
        settings=(settings := build_settings(tmp_path, "test-secret")),
        secret_store=EnvironmentSecretStore(settings),
        client_factory=factory,
    )

    result = service.analyze(ANALYSIS_REQUEST)

    assert result.overall_score == 70
    assert received_api_keys == ["test-secret"]
    assert client.requests == [ANALYSIS_REQUEST]


def test_gemini_key_is_validated_without_generating_content(tmp_path: Path) -> None:
    client = StubGeminiClient()
    service = GeminiAnalysisService(
        settings=(settings := build_settings(tmp_path, None)),
        secret_store=EnvironmentSecretStore(settings),
        client_factory=lambda api_key, configured_settings: client,
    )

    service.validate_api_key(" user-owned-key ")

    assert client.validation_calls == 1


class StubSDKResponse:
    def __init__(self, parsed: AIAnalysis) -> None:
        self.parsed = parsed
        self.text = parsed.model_dump_json()


class StubSDKModels:
    def __init__(self, response: StubSDKResponse) -> None:
        self.response = response
        self.model_names: list[str] = []

    def generate_content(
        self,
        model: str,
        contents: str,
        config: types.GenerateContentConfig,
    ) -> StubSDKResponse:
        self.model_names.append(model)
        if "Product Manager" in contents:
            assert config.response_mime_type == "application/json"
        else:
            assert contents == "Reply with OK."
        return self.response

    def list(self) -> list[object]:
        return [
            type(
                "ModelInfo",
                (),
                {"name": "models/gemini-test-flash", "supported_actions": ["generateContent"]},
            )()
        ]


class StubSDKClient:
    def __init__(self, response: StubSDKResponse) -> None:
        self.models = StubSDKModels(response)

    def __enter__(self) -> "StubSDKClient":
        return self

    def __exit__(
        self,
        exception_type: type[BaseException] | None,
        exception: BaseException | None,
        traceback: object,
    ) -> None:
        return None


def test_google_sdk_adapter_uses_structured_response_without_network(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    expected = StubGeminiClient().generate_analysis(ANALYSIS_REQUEST)
    sdk_client = StubSDKClient(StubSDKResponse(expected))
    received_keys: list[str] = []

    def create_sdk_client(
        *,
        api_key: str,
        http_options: types.HttpOptions,
    ) -> StubSDKClient:
        received_keys.append(api_key)
        assert http_options.timeout == 60_000
        return sdk_client

    monkeypatch.setattr("app.services.gemini.genai.Client", create_sdk_client)
    client = GoogleGeminiClient("test-secret", build_settings(tmp_path, None))

    result = client.generate_analysis(ANALYSIS_REQUEST)

    assert result == expected
    assert received_keys == ["test-secret"]
    assert sdk_client.models.model_names == ["gemini-test-flash"]


def test_google_sdk_validates_key_with_minimal_generation_request(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    expected = StubGeminiClient().generate_analysis(ANALYSIS_REQUEST)
    sdk_client = StubSDKClient(StubSDKResponse(expected))

    monkeypatch.setattr(
        "app.services.gemini.genai.Client",
        lambda **_: sdk_client,
    )
    client = GoogleGeminiClient("test-secret", build_settings(tmp_path, None))

    client.validate_access()

    assert sdk_client.models.model_names == ["gemini-test-flash"]


def test_google_sdk_uses_only_model_listed_for_current_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    expected = StubGeminiClient().generate_analysis(ANALYSIS_REQUEST)
    sdk_client = StubSDKClient(StubSDKResponse(expected))
    monkeypatch.setattr("app.services.gemini.genai.Client", lambda **_: sdk_client)
    settings = build_settings(tmp_path, None).model_copy(
        update={"gemini_model": "gemini-unavailable-model"}
    )

    result = GoogleGeminiClient("test-secret", settings).generate_analysis(ANALYSIS_REQUEST)

    assert result == expected
    assert sdk_client.models.model_names == ["gemini-test-flash"]


def test_model_selection_prefers_latest_alias_over_deprecated_version(
    tmp_path: Path,
) -> None:
    client = GoogleGeminiClient("test-secret", build_settings(tmp_path, None))

    selected = client._prefer_text_model(
        ("gemini-2.5-flash", "gemini-flash-latest", "gemini-3.6-flash")
    )

    assert selected == "gemini-flash-latest"


def test_model_selection_prefers_newest_version_without_latest_alias(
    tmp_path: Path,
) -> None:
    client = GoogleGeminiClient("test-secret", build_settings(tmp_path, None))

    selected = client._prefer_text_model(
        ("gemini-2.5-flash", "gemini-3.6-flash", "gemini-3.1-flash-lite")
    )

    assert selected == "gemini-3.6-flash"


def test_gemini_key_with_non_ascii_characters_is_rejected_before_request(
    tmp_path: Path,
) -> None:
    service = GeminiAnalysisService(
        settings=(settings := build_settings(tmp_path, None)),
        secret_store=EnvironmentSecretStore(settings),
        client_factory=lambda api_key, configured_settings: StubGeminiClient(),
    )

    with pytest.raises(GeminiConfigurationError, match="недопустимые символы"):
        service.validate_api_key("не-api-key")


@pytest.mark.parametrize(
    ("code", "message", "expected"),
    [
        (401, "API key not valid", "не принял API-ключ"),
        (403, "permission denied", "недостаточно прав"),
        (404, "not found", "не найдена доступная модель Gemini"),
        (429, "quota exhausted", "Квота Gemini"),
        (400, "free tier is not supported in your country", "биллинга"),
    ],
)
def test_gemini_api_errors_have_actionable_safe_messages(
    code: int,
    message: str,
    expected: str,
) -> None:
    error = errors.ClientError(code, {"error": {"message": message}})

    assert expected in user_message_for_gemini_error(error)


def test_gemini_offline_error_has_no_provider_detail() -> None:
    import httpx

    message = user_message_for_gemini_error(httpx.ConnectError("offline"))

    assert message == "Нет соединения с Gemini. Проверьте интернет и повторите попытку."
