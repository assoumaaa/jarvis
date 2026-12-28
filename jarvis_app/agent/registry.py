"""Typed tool arguments and a single result contract for the model."""

from dataclasses import dataclass
from inspect import getdoc
from typing import Literal

from pipecat.adapters.llm.schemas.function_schema import FunctionSchema
from pydantic import ConfigDict, TypeAdapter, ValidationError


@dataclass(frozen=True)
class Result:
    """Facts for the model. Only the voice pipeline handles standby."""

    status: Literal["data", "ok", "sent", "partial", "error", "unknown", "needs_input"]
    detail: str
    standby: Literal["silent", "after_reply"] | None = None

    def for_model(self):
        return {"status": self.status, "detail": self.detail[:4000]}


class Tools:
    def __init__(self, functions):
        self.functions = {f.__name__: f for f in functions}
        self.adapters = {f.__name__: TypeAdapter(f, config=ConfigDict(strict=True, extra="forbid")) for f in functions}

    def schemas(self):
        for name, function in self.functions.items():
            schema = self.adapters[name].json_schema()
            fields = schema.get("properties", {})
            properties = {k: {x: y for x, y in v.items() if x not in ("title", "default")} for k, v in fields.items()}
            yield FunctionSchema(name, getdoc(function), properties, schema.get("required", []))

    def run(self, name, args) -> Result:
        try:
            result = self.adapters[name].validate_python(args)
        except ValidationError as error:
            problem = error.errors(include_input=False)[0]
            return Result("error", f"Invalid {name} arguments {problem['loc']}: {problem['msg']}.")

        if not isinstance(result, Result):
            raise TypeError(f"{name} must return a Result")

        return result
