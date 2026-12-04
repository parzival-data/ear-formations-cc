"""Les tests ne peuvent pas ouvrir de connexion réseau réelle."""
import socket

import pytest


@pytest.fixture(autouse=True)
def forbid_network(monkeypatch):
    def denied(*args, **kwargs):
        raise AssertionError("Reseau interdit dans les tests ; utiliser une API simulee")
    monkeypatch.setattr(socket.socket, "connect", denied)
    monkeypatch.setattr(socket, "create_connection", denied)
