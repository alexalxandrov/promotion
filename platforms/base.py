"""Base contract for platform adapters."""
from __future__ import annotations

from abc import ABC, abstractmethod


class PlatformAdapter(ABC):
    name: str

    @abstractmethod
    def initialize(self, context) -> None:
        """Validate adapter configuration and prepare the public entry URL."""

    @abstractmethod
    def inspect_public_page(self, context) -> dict:
        """Inspect only the currently loaded public page."""
