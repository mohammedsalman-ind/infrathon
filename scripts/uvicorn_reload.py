"""Run the Uvicorn CLI with Windows worker restarts in a separate process group."""

from importlib import import_module
import signal

from uvicorn._subprocess import get_subprocess
from uvicorn.supervisors import ChangeReload


class WindowsReload(ChangeReload):
    def startup(self) -> None:
        super().startup()
        signal.signal(signal.SIGBREAK, self.signal_handler)

    def restart(self) -> None:
        # A console Ctrl+C sent to the worker PID hangs in an isolated process group.
        self.process.terminate()
        self.process.join()
        self.process = get_subprocess(config=self.config, target=self.target, sockets=self.sockets)
        self.process.start()

    def shutdown(self) -> None:
        if self.process.is_alive():
            self.process.terminate()
        super().shutdown()


if __name__ == "__main__":
    uvicorn_cli = import_module("uvicorn.main")
    uvicorn_cli.ChangeReload = WindowsReload
    uvicorn_cli.main()
