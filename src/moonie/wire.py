"""JSON encoding of `worker_api` dataclasses (stdlib only; shared with the worker)."""

import dataclasses
import enum
import types
from typing import Any, Union, get_args, get_origin


def to_wire(obj: Any) -> Any:
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return {f.name: to_wire(getattr(obj, f.name)) for f in dataclasses.fields(obj)}
    if isinstance(obj, enum.Enum):
        return obj.value
    if isinstance(obj, list | tuple):
        return [to_wire(v) for v in obj]
    return obj


def _convert(tp: Any, value: Any) -> Any:
    if value is None:
        return None
    origin = get_origin(tp)
    if origin in (Union, types.UnionType):
        for arg in get_args(tp):
            if arg is not type(None):
                return _convert(arg, value)
    if origin is list:
        (item,) = get_args(tp)
        return [_convert(item, v) for v in value]
    if isinstance(tp, type) and issubclass(tp, enum.Enum):
        return tp(value)
    if isinstance(tp, type) and dataclasses.is_dataclass(tp):
        return from_wire(tp, value)
    if tp is float and isinstance(value, int):
        return float(value)
    return value


def from_wire[T](cls: type[T], data: dict[str, Any]) -> T:
    """Build a dataclass from JSON, ignoring unknown keys."""
    hints = {f.name: f.type for f in dataclasses.fields(cls)}  # type: ignore[arg-type]
    kwargs = {k: _convert(hints[k], v) for k, v in data.items() if k in hints}
    return cls(**kwargs)
