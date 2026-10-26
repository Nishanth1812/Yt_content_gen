"""Reserved boundary for a future authorized provider integration."""

from typing import Iterable

from ..models import ClipSource
from .base import ProviderIssue


class ProviderConfigurationError(RuntimeError):
    """Raised when an authorized provider has not been configured."""


class AuthorizedProviderPlaceholder:
    """Fail closed until a creator/API integration and credentials exist."""

    provider_name = "authorized"
    issues: tuple[ProviderIssue, ...] = ()

    def __init__(self, provider_name: str = "authorized") -> None:
        self.provider_name = provider_name

    def iter_sources(self) -> Iterable[ClipSource]:
        raise ProviderConfigurationError(
            "Authorized ClipNova downloading is not configured. "
            "Supply licensed local files or add an authorized provider integration."
        )
