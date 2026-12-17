"""
Canonical audit registry.
Registers all audit checks and provides lookup.
"""

from typing import Optional


class AuditRegistry:
    def __init__(self):
        self._checks: dict[str, type] = {}

    def register(self, check_id: str, check_class: type):
        self._checks[check_id] = check_class

    def get(self, check_id: str) -> Optional[type]:
        return self._checks.get(check_id)

    def list(self) -> list[str]:
        return list(self._checks.keys())


# Global registry instance
registry = AuditRegistry()


def register_check(check_id: str, check_class: type):
    registry.register(check_id, check_class)


def get_check(check_id: str):
    return registry.get(check_id)


def list_checks():
    return registry.list()
