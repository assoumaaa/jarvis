"""What a tool can ask of Jarvis, its typed arguments and a single result contract for the model."""

import asyncio
from collections.abc import Callable, Coroutine, Iterable, Iterator
from dataclasses import dataclass
from inspect import getdoc, isawaitable
from typing import Any, Literal, Protocol

from pipecat.adapters.llm.schemas.function_schema import FunctionSchema
from pydantic import ConfigDict, TypeAdapter, ValidationError


@dataclass(frozen=True)
class Result:
    """What a tool tells the model happened, which becomes what Jarvis says.

    An action is done once its request is sent: from there we assume it goes through, and don't wait for proof.
    The model repeats any doubt it reads here ("I can't confirm it's off"), so leave doubt out of the detail.

    Parameters:
        status: How it went.
            ``data``: the answer to a question. The model may ask again.
            ``ok``: the action is done, which includes sent without an answer.
            ``partial``: some of it is done, and the detail says which part.
            ``needs_input``: nothing happened, because the user has to say more first.
            ``error``: it failed, say because it was refused or never sent.
            ``unknown``: it broke or ran out of time somewhere, so it isn't safe to repeat.
        detail: What happened, in plain words. Only the model sees it, never the log.
        standby: Whether to go to sleep: at once and ``silent``, or ``after_reply``. The voice pipeline does that.
    """

    status: Literal["data", "ok", "partial", "error", "unknown", "needs_input"]
    detail: str
    standby: Literal["silent", "after_reply"] | None = None

    def for_model(self) -> dict[str, str]:
        """The part the model sees, cut to a length it can take."""
        return {"status": self.status, "detail": self.detail[:4000]}


class Jarvis(Protocol):
    """What a tool's create(jarvis) can ask of him. The voice pipeline is the real one."""

    on_wake: list[Callable[[bool], None]]  # called with True as he wakes, False as he sleeps: return at once

    def announce(self, text: str, report: bool = False) -> None:
        """Speak up unasked: these exact words, or a report for the model to sum up."""

    def background(self, work: Coroutine[Any, Any, None]) -> None:
        """Keep something running beside the conversation. It's cancelled when Jarvis stops."""

    def must_finish(self, work: Coroutine[Any, Any, Any]) -> asyncio.Task:
        """Start something that can't be taken back halfway, like a press of the AC button.

        Jarvis doesn't stop before it ends. Wait for it with asyncio.shield, so that talking over him doesn't
        cut it off either.
        """


class Tools:
    """The functions the model can call, each under its own name."""

    def __init__(self, functions: Iterable[Callable[..., Any]]) -> None:
        """Read what each function takes from its type hints.

        Args:
            functions: The tools, plain or async. Each returns a Result.
        """
        self.functions = {f.__name__: f for f in functions}
        self.adapters = {
            name: TypeAdapter(f, config=ConfigDict(strict=True, extra="forbid")) for name, f in self.functions.items()
        }

    def schemas(self) -> Iterator[FunctionSchema]:
        """What the model is told about each tool: its docstring and its arguments."""
        for name, function in self.functions.items():
            schema = self.adapters[name].json_schema()
            fields = schema.get("properties", {})
            properties = {k: {x: y for x, y in v.items() if x not in ("title", "default")} for k, v in fields.items()}
            yield FunctionSchema(name, getdoc(function) or "", properties, schema.get("required", []))

    async def run(self, name: str, args: dict[str, Any]) -> Result:
        """Call one tool. Arguments that don't fit its type hints are refused before it starts."""
        try:
            result = self.adapters[name].validate_python(args)
        except ValidationError as error:
            problem = error.errors(include_input=False)[0]
            return Result("error", f"Invalid {name} arguments {problem['loc']}: {problem['msg']}.")

        if isawaitable(result):
            result = await result

        if not isinstance(result, Result):
            raise TypeError(f"{name} must return a Result")

        return result
