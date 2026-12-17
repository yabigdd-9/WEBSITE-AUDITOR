"""
Canonical audit registry.
Registers all audit checks and provides lookup.
"""




class AuditRegistry:
    def __init__(self):
        self._checks: dict[str, type] = {}

    def register(self, check_id: str, check_class: type):
        if not check_id.strip() or not isinstance(check_class, type):
            raise ValueError("Expected a check identifier and class")
        self._checks[check_id] = check_class

    def get(self, check_id: str) -> type | None:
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
