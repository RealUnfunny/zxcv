from __future__ import annotations

import os
import sys
from contextlib import contextmanager
from typing import Iterator

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

# Single shared console. NO_COLOR is respected by Rich automatically, but we also
# honor it explicitly so our own choices stay consistent.
_plain = False
console = Console(no_color=bool(os.environ.get("NO_COLOR")))


def configure(*, plain: bool = False) -> None:
    """Configure global UI mode. Call once from the CLI entrypoint."""
    global _plain, console
    _plain = plain or bool(os.environ.get("NO_COLOR"))
    # When plain, disable color and also soften fancy rendering.
    console = Console(no_color=_plain, highlight=False, force_terminal=not _plain if _plain else None)


def is_plain() -> bool:
    return _plain


def _safe(text: str, fallback: str) -> str:
    """Return ASCII-safe fallback on legacy Windows consoles."""
    if console.legacy_windows:
        return fallback
    return text


# -- semantic printers ---------------------------------------------------------

def info(msg: str) -> None:
    console.print(msg, style="cyan")


def success(msg: str) -> None:
    console.print(msg, style="green")


def warn(msg: str) -> None:
    console.print(msg, style="yellow")


def error(msg: str) -> None:
    console.print(msg, style="red")


def hint(msg: str) -> None:
    console.print(msg, style="dim")


def dim(msg: str) -> None:
    console.print(msg, style="dim")


# -- badges / labels -----------------------------------------------------------

def role_badge(role: str) -> Text:
    """Role badge for parts: OWNER (green) / RECEIVER (blue)."""
    r = role.upper()
    if r == "OWNER" or r == "SENDONLY":
        label = "OWNER" if r == "OWNER" else "SENDONLY"
        return Text(label, style="green")
    if r == "RECEIVER" or r == "RECEIVEONLY":
        label = "RECEIVER" if r == "RECEIVER" else "RECEIVEONLY"
        return Text(label, style="blue")
    return Text(r, style="yellow")


def state_text(state: str) -> Text:
    s = state.lower()
    if s in {"ok", "idle", "success", "passed", "up to date"}:
        return Text(state, style="green")
    if s in {"error", "failed", "failure"}:
        return Text(state, style="red")
    if s in {"syncing", "scanning", "unknown", "pending"}:
        return Text(state, style="yellow")
    return Text(state)


# -- structured output ---------------------------------------------------------

def print_kv(key: str, value: str, *, value_style: str = "") -> None:
    k = Text(f"{key}: ", style="dim")
    k.append(str(value), style=value_style)
    console.print(k)


def print_table(title: str, columns: list[str], rows: list[list[str | Text]]) -> None:
    table = Table(title=title, box=None if _plain else None, show_header=True, header_style="bold")
    for col in columns:
        table.add_column(col)
    for row in rows:
        table.add_row(*[c if isinstance(c, Text) else str(c) for c in row])
    console.print(table)


def print_panel(message: str, *, title: str = "Error", style: str = "red", hint_line: str | None = None) -> None:
    body = message.rstrip()
    if hint_line:
        body = body + "\n\n" + f"Try: {hint_line}"
    if _plain:
        console.print(f"[{title.upper()}]", style=style)
        console.print(body)
    else:
        console.print(Panel(body, title=title, border_style=style, title_align="left"))


def print_failure(message: str, *, detail: str = "", hint_line: str = "") -> None:
    """Print a red Panel with tail of command output and a one-line 'what to try next'."""
    tail = detail.rstrip()
    # keep tail bounded
    lines = tail.splitlines()
    if len(lines) > 40:
        lines = ["... (output trimmed) ..."] + lines[-40:]
    tail = "\n".join(lines)
    body = message.rstrip()
    if tail:
        body = body + "\n\n" + tail
    print_panel(body, title="FAILED", style="red", hint_line=hint_line or None)


@contextmanager
def spinner(message: str) -> Iterator[None]:
    """Spinner for long operations. No-op spinner in plain mode."""
    if _plain:
        console.print(f"... {message}")
        yield
        return
    with console.status(message, spinner="dots"):
        yield


def rule(title: str = "") -> None:
    if _plain:
        console.print(f"== {title} ==" if title else "----------")
    else:
        console.rule(title)
