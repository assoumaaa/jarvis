"""The model's tools: plain functions whose signatures and docstrings are their schemas."""

from inspect import getdoc, signature

from pipecat.adapters.llm.schemas.function_schema import FunctionSchema
from pydantic import ConfigDict, TypeAdapter, ValidationError

# Every tool can carry a few words to speak while it runs, so a request that needs an action is answered
# as fast as one that doesn't. The runner voices it; the tool never sees it. One declared `-> None` has no words,
# and any tool that returns None ends the request there, without another reply.
SAY = {
    "type": "string",
    "description": "A few words to speak at once while this runs, in your voice, "
    "e.g. \"Turning it off, sir.\" or \"Let me look, sir.\" Don't claim it's done.",
}


class Tools:
    def __init__(self, functions):
        self.functions = {f.__name__: f for f in functions}
        self.adapters = {f.__name__: TypeAdapter(f, config=ConfigDict(strict=True, extra="forbid")) for f in functions}

    def schemas(self):
        for name, function in self.functions.items():
            schema = self.adapters[name].json_schema()
            fields = schema.get("properties", {})
            properties = {k: {x: y for x, y in v.items() if x not in ("title", "default")} for k, v in fields.items()}
            if signature(function).return_annotation is not None:
                properties["say"] = SAY
            yield FunctionSchema(name, getdoc(function), properties, schema.get("required", []))

    def run(self, name, args):
        """What the tool returned, what was wrong with its arguments, or None if there's nothing to say."""
        try:
            result = self.adapters[name].validate_python(args)
        except ValidationError as error:
            problem = error.errors(include_input=False)[0]
            return f"Invalid {name} arguments {problem['loc']}: {problem['msg']}."
        return None if result is None else str(result)
