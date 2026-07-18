#!/usr/bin/env python3
"""
Study Bible CLI

Command-line interface exposing every MCP tool as a subcommand.
Subcommands are generated dynamically from the TOOLS schemas in tools.py,
so new tools added to the MCP server appear here automatically.

Usage:
    studybible list-tools
    studybible lookup-verse "John 3:16"
    studybible word-study --strongs G26
    studybible search-lexicon "love" --language greek --limit 5
    studybible get-cross-references "Genesis 1:1" --raw
"""

import asyncio
import logging
import os
import sys
from typing import Any

import click

from . import server as server_mod
from .database import StudyBibleDB
from .server import _TOOL_HANDLERS, get_db_path
from .tools import TOOLS

# Map JSON Schema scalar types to click parameter types.
_TYPE_MAP = {
    "string": str,
    "integer": int,
    "number": float,
    "boolean": bool,
}


def _short_help(description: str) -> str:
    """First meaningful line of a tool description, for `studybible --help`."""
    for line in description.strip().splitlines():
        line = line.strip()
        if line:
            return line if len(line) <= 78 else line[:75] + "..."
    return ""


async def _run_tool(name: str, arguments: dict[str, Any]) -> str:
    """Initialize the database and dispatch to the MCP tool handler."""
    db_path = get_db_path()
    if not db_path.exists():
        raise click.ClickException(
            f"Database not found at {db_path}. "
            "Run 'python scripts/build_database.py' first, or set STUDY_BIBLE_DB."
        )

    server_mod.db = StudyBibleDB(db_path)
    await server_mod.db.connect()
    try:
        contents = await _TOOL_HANDLERS[name](arguments)
        return "\n\n".join(c.text for c in contents)
    finally:
        await server_mod.db.close()
        server_mod.db = None


def _print_output(text: str, raw: bool) -> None:
    """Render markdown via rich when attached to a TTY, plain text otherwise."""
    if raw or not sys.stdout.isatty():
        click.echo(text)
        return
    try:
        from rich.console import Console
        from rich.markdown import Markdown

        Console().print(Markdown(text))
    except ImportError:
        click.echo(text)


def _make_command(tool) -> click.Command:
    """Build a click command from an MCP Tool's input schema."""
    schema = tool.inputSchema or {}
    properties: dict[str, Any] = schema.get("properties", {})
    required = set(schema.get("required", []))

    params: list[click.Parameter] = []

    # A single required string parameter becomes a positional argument
    # (e.g. `studybible lookup-verse "John 3:16"`); everything else is an option.
    positional = None
    if len(required) == 1:
        (only,) = required
        if properties.get(only, {}).get("type") == "string":
            positional = only

    for prop_name, prop in properties.items():
        prop_type = prop.get("type", "string")
        description = prop.get("description", "")

        if prop_name == positional:
            params.append(click.Argument([prop_name]))
            continue

        opt = f"--{prop_name.replace('_', '-')}"
        if prop_type == "boolean":
            default = prop.get("default")
            params.append(
                click.Option(
                    [f"{opt}/--no-{prop_name.replace('_', '-')}"],
                    default=default,
                    help=description,
                )
            )
        elif "enum" in prop:
            params.append(
                click.Option(
                    [opt],
                    type=click.Choice(prop["enum"]),
                    required=prop_name in required,
                    help=description,
                )
            )
        else:
            params.append(
                click.Option(
                    [opt],
                    type=_TYPE_MAP.get(prop_type, str),
                    required=prop_name in required,
                    help=description,
                )
            )

    params.append(
        click.Option(
            ["--raw"],
            is_flag=True,
            default=False,
            help="Print raw markdown instead of rendering with rich.",
        )
    )

    def callback(**kwargs):
        raw = kwargs.pop("raw", False)
        arguments = {k: v for k, v in kwargs.items() if v is not None}
        text = asyncio.run(_run_tool(tool.name, arguments))
        _print_output(text, raw)

    return click.Command(
        tool.name.replace("_", "-"),
        params=params,
        callback=callback,
        help=tool.description,
        short_help=_short_help(tool.description),
    )


@click.group(help="Study Bible CLI — Greek/Hebrew lexicons, cross-references, and study tools.")
@click.option("--db-path", type=click.Path(), envvar="STUDY_BIBLE_DB",
              help="Path to SQLite database (overrides auto-detection).")
def cli(db_path: str | None):
    # Server modules log at INFO for MCP transports; keep CLI output clean.
    logging.getLogger().setLevel(logging.WARNING)
    if db_path:
        os.environ["STUDY_BIBLE_DB"] = db_path


@cli.command("list-tools")
def list_tools_cmd():
    """List all available tools with a one-line summary."""
    width = max(len(t.name) for t in TOOLS) + 2
    for tool in TOOLS:
        name = tool.name.replace("_", "-")
        click.echo(f"{name:<{width}}{_short_help(tool.description)}")


@cli.command("db-info")
def db_info_cmd():
    """Show the resolved database path and whether it exists."""
    path = get_db_path()
    status = "found" if path.exists() else "MISSING (run scripts/build_database.py)"
    click.echo(f"{path} — {status}")


for _tool in TOOLS:
    if _tool.name in _TOOL_HANDLERS:
        cli.add_command(_make_command(_tool))


def main():
    cli()


if __name__ == "__main__":
    main()
