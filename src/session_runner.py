from __future__ import annotations

from types import TracebackType

from src.domain import AuthSession, Credentials, ExecutionRecord, StepStatus
from src.ports import AuthGateway, ExecutionObserver


class ConsoleExecutionObserver:
    """Registra e imprime cada acción realizada durante la ejecución."""

    def __init__(self) -> None:
        self._records: list[ExecutionRecord] = []

    @property
    def records(self) -> tuple[ExecutionRecord, ...]:
        return tuple(self._records)

    def record(self, step: str, detail: str, status: StepStatus = StepStatus.OK) -> None:
        entry = ExecutionRecord(step=step, detail=detail, status=status)
        self._records.append(entry)
        print(f"[{entry.status.value}] {entry.step}: {entry.detail}")


class SessionLifecycle:
    """Context manager que garantiza el cierre de sesión al finalizar el script."""

    def __init__(
        self,
        gateway: AuthGateway,
        credentials: Credentials,
        observer: ExecutionObserver,
    ) -> None:
        self._gateway = gateway
        self._credentials = credentials
        self._observer = observer
        self._session: AuthSession | None = None

    def __enter__(self) -> AuthSession:
        self._session = self._gateway.login(self._credentials)
        self._observer.record(
            "LOGIN",
            f"Sesión iniciada como '{self._session.account_name}' (ID: {self._session.account_id})",
        )
        return self._session

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> bool:
        if self._session is not None and self._session.active:
            self._gateway.logout(self._session)
            self._observer.record(
                "LOGOUT",
                f"Sesión cerrada correctamente para '{self._session.account_name}'",
            )
        return False
