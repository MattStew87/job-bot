"""The CLI and authenticated local dashboard dispatch through this registry."""

import inspect
from collections.abc import Callable
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, ValidationError, create_model

from .db import Problem, Store, require


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


@dataclass(frozen=True)
class Command:
    run: Callable
    schema: type[BaseModel]
    owner_only: bool


commands: dict[str, Command] = {}


def tool(*, owner=False):
    def register(fn):
        fields = {
            name: (arg.annotation, ... if arg.default is inspect.Parameter.empty else arg.default)
            for name, arg in inspect.signature(fn).parameters.items()
            if name != "store"
        }
        model = create_model(fn.__name__, __base__=Input, **fields)
        require(fn.__name__ not in commands, "Duplicate command.")
        commands[fn.__name__] = Command(fn, model, owner)
        return fn

    return register


def dispatch(store: Store, name: str, payload: dict, *, owner=False):
    command = commands.get(name)
    require(command and (not command.owner_only or owner), "Unknown or restricted tool.")
    try:
        args = command.schema.model_validate(payload)
    except ValidationError as exc:
        fields = sorted({".".join(str(x) for x in err["loc"]) for err in exc.errors()})
        raise Problem("Invalid input. Check " + ", ".join(fields[:5])) from None
    return command.run(store, **dict(args))


def schemas(names=()):
    available = {name: c for name, c in commands.items() if not c.owner_only}
    require(set(names) <= available.keys(), "Unknown or restricted tool.")
    return {name: available[name].schema.model_json_schema() for name in sorted(set(names) or available)}
