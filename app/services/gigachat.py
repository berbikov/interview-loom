import logging
import time
from uuid import uuid4

import httpx
from pydantic import BaseModel, ValidationError

from app.config import Settings
from app.schemas import AIAnalysis
from app.services.gemini import (
    AnalysisRequest,
    GeminiAnalysisError,
    GeminiConfigurationError,
    GoogleGeminiClient,
    InterviewChatRequest,
)
from app.services.secret_store import SecretStoreError, SecretStoreProtocol

logger = logging.getLogger(__name__)
OAUTH_URL = "https://ngw.devices.sberbank.ru:9443/api/v2/oauth"
API_ROOT = "https://api.giga.chat/v1"


class TokenResponse(BaseModel):
    access_token: str
    expires_at: int


class ChatMessage(BaseModel):
    content: str


class ChatChoice(BaseModel):
    message: ChatMessage


class ChatResponse(BaseModel):
    choices: list[ChatChoice]
    model: str | None = None


def normalize_gigachat_credentials(credentials: str) -> str:
    normalized = credentials.strip()
    if normalized.lower().startswith("basic "):
        normalized = normalized[6:].strip()
    if not normalized or not normalized.isascii() or any(char.isspace() for char in normalized):
        raise GeminiConfigurationError(
            "Ключ авторизации GigaChat содержит недопустимые символы."
        )
    return normalized


def gigachat_error_message(error: httpx.HTTPStatusError) -> str:
    code = error.response.status_code
    if code in {401, 403}:
        return "GigaChat не принял ключ авторизации или scope проекта."
    if code == 429:
        return "Квота GigaChat исчерпана или превышен лимит запросов."
    if code == 404:
        return "Выбранная модель GigaChat недоступна для этого проекта."
    return "GigaChat временно недоступен. Повторите попытку позже."


class GigaChatAnalysisService:
    provider_name = "gigachat"

    def __init__(self, settings: Settings, secret_store: SecretStoreProtocol) -> None:
        self.settings = settings
        self.secret_store = secret_store
        self.model_name = settings.gigachat_model
        self._access_token: str | None = None
        self._expires_at_seconds = 0.0

    @property
    def is_configured(self) -> bool:
        try:
            return self.secret_store.get_gigachat_credentials() is not None
        except SecretStoreError:
            return False

    def _credentials(self) -> str:
        try:
            value = self.secret_store.get_gigachat_credentials()
        except SecretStoreError as error:
            raise GeminiConfigurationError(str(error)) from error
        if value is None:
            raise GeminiConfigurationError(
                "Добавьте ключ авторизации GigaChat в настройках."
            )
        return normalize_gigachat_credentials(value)

    def _token_for(self, credentials: str) -> str:
        if self._access_token and time.time() < self._expires_at_seconds - 30:
            return self._access_token
        try:
            response = httpx.post(
                OAUTH_URL,
                headers={
                    "Authorization": f"Basic {credentials}",
                    "RqUID": str(uuid4()),
                    "Accept": "application/json",
                },
                data={"scope": self.settings.gigachat_scope},
                timeout=self.settings.gigachat_timeout_seconds,
            )
            response.raise_for_status()
            token = TokenResponse.model_validate(response.json())
        except httpx.HTTPStatusError as error:
            raise GeminiConfigurationError(gigachat_error_message(error)) from error
        except (httpx.HTTPError, ValidationError, ValueError) as error:
            raise GeminiConfigurationError(
                "Не удалось подключиться к GigaChat. Проверьте сеть и сертификаты."
            ) from error
        self._access_token = token.access_token
        self._expires_at_seconds = token.expires_at / 1000
        return token.access_token

    def validate_api_key(self, api_key: str) -> None:
        credentials = normalize_gigachat_credentials(api_key)
        token = self._token_for(credentials)
        try:
            response = httpx.get(
                f"{API_ROOT}/models",
                headers={"Authorization": f"Bearer {token}"},
                timeout=self.settings.gigachat_timeout_seconds,
            )
            response.raise_for_status()
        except httpx.HTTPStatusError as error:
            raise GeminiConfigurationError(gigachat_error_message(error)) from error
        except httpx.HTTPError as error:
            raise GeminiConfigurationError(
                "Не удалось проверить GigaChat. Проверьте сеть и сертификаты."
            ) from error

    def _chat(self, prompt: str, *, structured: bool) -> str:
        token = self._token_for(self._credentials())
        if structured:
            prompt = (
                f"{prompt}\n\nВерни только JSON без Markdown. "
            )
            # Keep the schema compact: local Pydantic validation remains authoritative.
            prompt += (
                '\nОбязательные поля: overall_score; criteria со structure, specificity, '
                'relevance, clarity, confidence; summary; strengths; weaknesses; '
                'filler_words; recommendations; improved_answer; follow_up_question.'
            )
        try:
            response = httpx.post(
                f"{API_ROOT}/chat/completions",
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "model": self.settings.gigachat_model,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.2,
                    "max_tokens": 4096,
                },
                timeout=self.settings.gigachat_timeout_seconds,
            )
            response.raise_for_status()
            result = ChatResponse.model_validate(response.json())
        except httpx.HTTPStatusError as error:
            raise GeminiAnalysisError(gigachat_error_message(error)) from error
        except (httpx.HTTPError, ValidationError, ValueError) as error:
            raise GeminiAnalysisError(
                "GigaChat вернул невалидный ответ или недоступен по сети."
            ) from error
        if not result.choices:
            raise GeminiAnalysisError("GigaChat не вернул результат.")
        if result.model:
            self.model_name = result.model
        return result.choices[0].message.content.strip()

    def analyze(self, request: AnalysisRequest) -> AIAnalysis:
        content = self._chat(GoogleGeminiClient._build_prompt(request), structured=True)
        if content.startswith("```"):
            content = content.strip("`").removeprefix("json").strip()
        try:
            return AIAnalysis.model_validate_json(content)
        except (ValidationError, ValueError) as error:
            logger.warning("GigaChat returned invalid structured analysis")
            raise GeminiAnalysisError(
                "GigaChat вернул ответ в неожиданном формате. Повторите анализ."
            ) from error

    def chat(self, request: InterviewChatRequest) -> str:
        prompt = (
            f"Должность: {request.role}\nВопрос: {request.interview_question}\n"
            f"Ответ кандидата: {request.transcript}\nВопрос пользователя: {request.question}\n"
            "Ответь по-русски кратко и практично, не выдумывай факты."
        )
        return self._chat(prompt, structured=False)
