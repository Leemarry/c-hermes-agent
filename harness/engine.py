"""Interface for independently hosted assistants."""
from typing import Protocol

class Engine(Protocol):
    name: str

    def available(self) -> bool:
        ...

    def ask(self, prompt: str) -> str:
        ...
