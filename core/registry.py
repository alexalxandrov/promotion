"""Explicit registry for supported platform adapters and scenarios."""
from __future__ import annotations


class Registry:
    def __init__(self) -> None:
        self._platforms = {}
        self._scenarios = {}

    def register_platform(self, name: str, adapter_class) -> None:
        key = name.strip().lower()
        if not key or key in self._platforms:
            raise ValueError(f"Platform is empty or already registered: {name!r}")
        self._platforms[key] = adapter_class

    def register_scenario(self, name: str, scenario_class) -> None:
        key = name.strip().lower()
        if not key or key in self._scenarios:
            raise ValueError(f"Scenario is empty or already registered: {name!r}")
        self._scenarios[key] = scenario_class

    def create_platform(self, name: str):
        try:
            return self._platforms[name.lower()]()
        except KeyError as exc:
            raise ValueError(f"Platform is not registered: {name}") from exc

    def create_scenario(self, name: str):
        try:
            return self._scenarios[name.lower()]()
        except KeyError as exc:
            raise ValueError(f"Scenario is not registered: {name}") from exc

    @property
    def platforms(self) -> tuple[str, ...]:
        return tuple(sorted(self._platforms))

    @property
    def scenarios(self) -> tuple[str, ...]:
        return tuple(sorted(self._scenarios))
