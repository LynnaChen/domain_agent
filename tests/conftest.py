"""No outbound requests or sibling-package imports in acceptance tests."""
import socket
import sys
import pytest


class RejectLegacyImport:
    def find_spec(self, fullname, path, target=None):
        if fullname == "demo_4" or fullname.startswith("demo_4."):
            # find_spec is also used by the explicit isolation assertion.
            raise ModuleNotFoundError(fullname)
        return None


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    finder = RejectLegacyImport()
    sys.meta_path.insert(0, finder)
    def reject(*args, **kwargs):
        raise AssertionError("P0 tests cannot connect to network endpoints")
    monkeypatch.setattr(socket.socket, "connect", reject)
    monkeypatch.setattr(socket.socket, "connect_ex", reject)
    try:
        yield
    finally:
        sys.meta_path.remove(finder)
