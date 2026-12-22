"""The model's tools: plain functions whose signatures and docstrings are their schemas."""

from collections.abc import Callable
from dataclasses import dataclass
from inspect import getdoc, signature
from typing import get_args

from pipecat.adapters.llm.schemas.function_schema import FunctionSchema
from pydantic import ConfigDict, TypeAdapter, ValidationError

# Most tools can carry a few words to speak while it runs, so a request that needs an action is answered
# as fast as one that doesn't. The runner voices it; the tool never sees it. One declared `-> None` has no words,
# and any tool that returns None ends the request there, without another reply.
SAY = {
    "type": "string",
    "description": "A few words to speak at once while this runs, in your voice, "
    "e.g. \"Turning it off, sir.\" or \"Let me look, sir.\" Don't claim it's done.",
}


@dataclass(frozen=True)
class Receipt:
    """A direct spoken result and the context to retain for later actions."""

    context: str
    spoken: str
    then: Callable | None = None  # called once the whole request is done, if this was its last action


def no_preamble(function):
    """Suppress model-written preambles. A slow call can still get a neutral acknowledgment."""
    function.no_preamble = True
    return function


class Tools:
    def __init__(self, functions):
        self.functions = {f.__name__: f for f in functions}
        self.adapters = {f.__name__: TypeAdapter(f, config=ConfigDict(strict=True, extra="forbid")) for f in functions}

    def can_acknowledge(self, name):
        return signature(self.functions[name]).return_annotation is not None

    def allows_say(self, name):
        return self.can_acknowledge(name) and not getattr(self.functions[name], "no_preamble", False)

    def schemas(self):
        for name, function in self.functions.items():
            schema = self.adapters[name].json_schema()
            fields = schema.get("properties", {})
            properties = {k: {x: y for x, y in v.items() if x not in ("title", "default")} for k, v in fields.items()}

            if self.allows_say(name):
                properties["say"] = SAY

            result = signature(function).return_annotation
            if result is Receipt or Receipt in get_args(result):
                properties["more_actions"] = {
                    "type": "boolean",
                    "description": "True only if another distinct action in this request still needs a tool call.",
                }

            yield FunctionSchema(name, getdoc(function), properties, schema.get("required", []))

    def run(self, name, args):
        """What the tool returned, what was wrong with its arguments, or None if there's nothing to say."""
        try:
            result = self.adapters[name].validate_python(args)
        except ValidationError as error:
            problem = error.errors(include_input=False)[0]
            return f"Invalid {name} arguments {problem['loc']}: {problem['msg']}."

        return result if result is None or isinstance(result, Receipt) else str(result)
