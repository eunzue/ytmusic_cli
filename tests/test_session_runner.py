from __future__ import annotations

import unittest

from src.domain import AuthSession, Credentials, ExecutionRecord, StepStatus
from src.session_runner import SessionLifecycle


class _FakeGateway:
    def __init__(self) -> None:
        self.logged_out = False

    def login(self, credentials: Credentials) -> AuthSession:
        return AuthSession("Usuario Demo", "UC123", "token-demo")

    def logout(self, session: AuthSession) -> None:
        session.invalidate()
        self.logged_out = True


class _MemoryObserver:
    def __init__(self) -> None:
        self.records: list[ExecutionRecord] = []

    def record(self, step: str, detail: str, status: StepStatus = StepStatus.OK) -> None:
        self.records.append(ExecutionRecord(step=step, detail=detail, status=status))


class TestSessionLifecycle(unittest.TestCase):
    def test_guarantees_logout_even_when_inner_task_fails(self) -> None:
        gateway = _FakeGateway()
        observer = _MemoryObserver()
        creds = Credentials("id", "sec", "ref")

        with (
            self.assertRaises(RuntimeError),
            SessionLifecycle(gateway, creds, observer) as session,
        ):
            self.assertTrue(session.active)
            raise RuntimeError("Fallo simulado")

        self.assertTrue(gateway.logged_out)
        self.assertEqual([r.step for r in observer.records], ["LOGIN", "LOGOUT"])
