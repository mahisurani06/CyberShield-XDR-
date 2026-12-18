from abc import ABC, abstractmethod

from app.schemas.response_execution import (
    ProviderResult,
    ResponseExecutionRequest,
)


class ResponseProvider(ABC):
    @property
    @abstractmethod
    def provider_name(self) -> str:
        ...

    @property
    @abstractmethod
    def provider_type(self) -> str:
        ...

    @abstractmethod
    def supports(self, action_type: str) -> bool:
        ...

    @abstractmethod
    def execute(self, request: ResponseExecutionRequest) -> ProviderResult:
        ...


class ResponseProviderRegistry:
    def __init__(self) -> None:
        self._providers: dict[str, ResponseProvider] = {}

    def register(self, provider: ResponseProvider) -> None:
        name = provider.provider_name.strip().lower()
        if not name:
            raise ValueError("Provider name must not be empty")
        if name in self._providers:
            raise ValueError(f"Provider already registered: {name}")
        self._providers[name] = provider

    def get(self, provider_name: str) -> ResponseProvider:
        provider = self._providers.get(provider_name.strip().lower())
        if provider is None:
            raise ValueError(f"Unknown provider: {provider_name}")
        return provider

    def validate_action(self, provider_name: str, action_type: str) -> ResponseProvider:
        provider = self.get(provider_name)
        if not provider.supports(action_type.strip().upper()):
            raise ValueError(
                f"Provider {provider.provider_name} does not support "
                f"action type {action_type}"
            )
        return provider
