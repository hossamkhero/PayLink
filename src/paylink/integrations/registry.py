"""Finds the adapter for a biller by its adapter_key (Factory).

A biller's folder registers its adapter with @register("<key>") in its adapter.py. load_adapters()
imports every such folder, so adding a biller means adding a folder and a catalog row, nothing else
(NFR-4, HC8).
"""

import importlib
import pkgutil
from collections.abc import Callable
from typing import Any

import paylink.integrations
from paylink.integrations.base import BillerAdapter

ADAPTERS: dict[str, type[BillerAdapter]] = {}


def register(key: str) -> Callable[[type[BillerAdapter]], type[BillerAdapter]]:
    def add(adapter: type[BillerAdapter]) -> type[BillerAdapter]:
        if key in ADAPTERS and ADAPTERS[key] is not adapter:
            raise ValueError(f"two adapters registered as {key!r}")

        ADAPTERS[key] = adapter

        return adapter

    return add


def load_adapters() -> None:
    """Imports integrations/<biller>/adapter.py for every biller folder."""
    for folder in pkgutil.iter_modules(paylink.integrations.__path__):
        if folder.ispkg:
            importlib.import_module(f"paylink.integrations.{folder.name}.adapter")


class UnknownAdapter(LookupError):
    pass


def build_adapter(adapter_key: str, config: dict[str, Any], timeout_seconds: int) -> BillerAdapter:
    """The adapter for a biller row: build_adapter(b.adapter_key, b.config, b.timeout_seconds)."""
    load_adapters()

    if adapter_key not in ADAPTERS:
        raise UnknownAdapter(f"no adapter registered as {adapter_key!r}")

    return ADAPTERS[adapter_key](config=config, timeout_seconds=timeout_seconds)
