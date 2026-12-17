"""Command-line interface (Typer) for steb.

The ``steb`` entry point:

* ``steb run -- <command>`` runs a command and records its failure (or suggests linking a fix
  when a previously failing command now succeeds).
* ``steb fix <id>`` links a fix (commit + diff, note, URL) to a record.
* ``steb list`` / ``steb show <id>`` / ``steb rm <id>`` browse and manage the memory.
* ``steb search <error>`` runs hybrid retrieval; ``steb index`` updates the embeddings.
* ``steb ingest <file> --source stackoverflow`` loads external knowledge (incremental, with
  ``--prune`` to delete documents no longer in the file).
* ``steb ask <error>`` runs the LangGraph agent for a cited answer (``--via-mcp`` routes its tool
  calls through the steb MCP server).

Error text arguments accept ``-`` to read from stdin (``python app.py 2>&1 | steb search -``).
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Annotated

import typer

from steb import __version__
from steb.capture.runner import CommandNotFoundError
from steb.capture.service import capture_command, link_fix_from_git, open_store
from steb.retrieval.hybrid import MODES, SearchFilters, build_retriever
from steb.store.models import ErrorRecord, Status

app = typer.Typer(
    name="steb",
    help="steb - seen this error before. A personal error memory for developers.",
    no_args_is_help=True,
    add_completion=False,
)


def _version_callback(value: bool) -> None:
    """Print the version and exit when ``--version`` is passed.

    Args:
        value: Whether the flag was given.
    """
    if value:
        typer.echo(f"steb {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: bool = typer.Option(
        False,
        "--version",
        callback=_version_callback,
        is_eager=True,
        help="Show the version and exit.",
    ),
) -> None:
    """Run the steb command-line interface."""


def _say(msg: str) -> None:
    """Print a steb status line to stderr (stdout belongs to the wrapped command)."""
    typer.echo(f"steb: {msg}", err=True)


def _short(sha: str | None) -> str:
    return sha[:10] if sha else ""


def _fix_summary(rec: ErrorRecord) -> str | None:
    if not rec.fixes:
        return None
    fix = rec.fixes[-1]
    parts = [f"on {fix.created_at[:10]}"]
    if fix.commit_sha:
        parts.append(f"commit {_short(fix.commit_sha)}")
    if fix.note:
        parts.append(f'note: "{fix.note}"')
    if fix.url:
        parts.append(fix.url)
    return ", ".join(parts)


@app.command(
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
    no_args_is_help=True,
)
def run(
    command: Annotated[list[str], typer.Argument(help="The command to run, after `--`.")],
    quiet: Annotated[bool, typer.Option("--quiet", "-q", help="Don't echo stderr live.")] = False,
) -> None:
    """Run COMMAND; if it fails, record the error with its context.

    Example: steb run -- python app.py
    """
    with open_store() as store:
        try:
            outcome = capture_command(command, store, echo=not quiet)
        except CommandNotFoundError as exc:
            _say(str(exc))
            raise typer.Exit(127) from exc
        if outcome.exit_code == 0:
            if outcome.pending is not None:
                p = outcome.pending
                _say(
                    f"this command failed before with #{p.id} ({p.headline[:80]}). "
                    f"If your change fixed it: steb fix {p.id} --commit HEAD --note '...'"
                )
            raise typer.Exit(0)
        rec = outcome.record
        if rec is None or outcome.upsert is None:
            _say(f"command failed with exit code {outcome.exit_code} (no stderr to record)")
            raise typer.Exit(outcome.exit_code)
        if outcome.upsert.created:
            _say(f"recorded new error #{rec.id}: {rec.headline[:100]}")
            _say(f"once fixed: steb fix {rec.id} --commit <sha> --note '...'")
        else:
            _say(
                f"seen this error before: #{rec.id}, {rec.occurrence_count} times "
                f"(first {rec.first_seen[:10]})"
            )
            summary = _fix_summary(rec)
            if summary:
                _say(f"last time you fixed it {summary}. Details: steb show {rec.id}")
            else:
                _say(f"not fixed yet. Details: steb show {rec.id}")
        raise typer.Exit(outcome.exit_code)


@app.command()
def fix(
    record_id: Annotated[int, typer.Argument(help="Record id (see `steb list`).")],
    commit: Annotated[
        str | None, typer.Option("--commit", "-c", help="Commit that fixed it (sha, HEAD, ...).")
    ] = None,
    note: Annotated[str | None, typer.Option("--note", "-n", help="What fixed it.")] = None,
    url: Annotated[str | None, typer.Option("--url", "-u", help="Link to a source.")] = None,
) -> None:
    """Link a fix to a record and mark it resolved."""
    if not any((commit, note, url)):
        _say("give at least one of --commit, --note or --url")
        raise typer.Exit(2)
    with open_store() as store:
        try:
            fx = link_fix_from_git(store, record_id, commit=commit, note=note, url=url)
        except KeyError as exc:
            _say(f"no record #{record_id}")
            raise typer.Exit(1) from exc
        except ValueError as exc:
            _say(str(exc))
            raise typer.Exit(1) from exc
    what = ", ".join(
        x
        for x in (
            f"commit {_short(fx.commit_sha)}" if fx.commit_sha else "",
            "diff stored" if fx.diff else "",
            "note" if fx.note else "",
            "url" if fx.url else "",
        )
        if x
    )
    typer.echo(f"linked fix #{fx.id} to record #{record_id} ({what}); record is now resolved")


@app.command("list")
def list_cmd(
    status: Annotated[
        Status | None, typer.Option("--status", "-s", help="Filter by status.")
    ] = None,
    project: Annotated[
        str | None, typer.Option("--project", "-p", help="Filter by project.")
    ] = None,
    source: Annotated[str | None, typer.Option(help="Filter by source.")] = None,
    limit: Annotated[int, typer.Option("--limit", "-l", help="Max rows.")] = 20,
) -> None:
    """List recorded errors, most recently seen first."""
    with open_store() as store:
        records = store.list_records(limit=limit, status=status, project=project, source=source)
    if not records:
        typer.echo("no records")
        return
    for r in records:
        mark = "fixed" if r.status == Status.RESOLVED else "open "
        where = r.project or r.source
        typer.echo(
            f"#{r.id:<5} {mark} x{r.occurrence_count:<3} {r.last_seen[:10]}  "
            f"{where[:18]:<18} {r.headline[:70]}"
        )


@app.command()
def show(record_id: Annotated[int, typer.Argument(help="Record id.")]) -> None:
    """Show a record with its context, occurrences and fixes."""
    with open_store() as store:
        rec = store.get(record_id)
    if rec is None:
        _say(f"no record #{record_id}")
        raise typer.Exit(1)
    typer.echo(f"record #{rec.id}  [{rec.status}]  {rec.headline}")
    typer.echo(f"  source:      {rec.source}" + (f"  {rec.url}" if rec.url else ""))
    typer.echo(f"  project:     {rec.project or '-'}")
    typer.echo(
        f"  language:    {rec.language}" + (f"  library: {rec.library}" if rec.library else "")
    )
    if rec.packages:
        typer.echo("  packages:    " + ", ".join(f"{k}=={v}" for k, v in rec.packages.items()))
    typer.echo(f"  os:          {rec.os or '-'}   python {rec.python_version or '-'}")
    typer.echo(f"  fingerprint: {rec.fingerprint}")
    typer.echo(f"  seen:        {rec.occurrence_count}x, {rec.first_seen} -> {rec.last_seen}")
    if rec.occurrences:
        typer.echo("  occurrences:")
        for o in rec.occurrences[-5:]:
            branch = (
                f" {o.git_branch}@{_short(o.git_commit)}" if o.git_branch or o.git_commit else ""
            )
            typer.echo(f"    {o.timestamp}{branch}  exit {o.exit_code}  $ {o.command}")
    if rec.fixes:
        typer.echo("  fixes:")
        for f in rec.fixes:
            typer.echo(
                f"    fix #{f.id} {f.created_at[:10]}"
                + (f" commit {_short(f.commit_sha)}" if f.commit_sha else "")
                + (f" {f.url}" if f.url else "")
            )
            if f.note:
                typer.echo(f"      note: {f.note}")
    if rec.solution:
        typer.echo("  solution:")
        typer.echo("    " + rec.solution[:1500].replace("\n", "\n    "))
    typer.echo("  error:")
    typer.echo("    " + rec.raw_text.strip()[-3000:].replace("\n", "\n    "))


@app.command()
def rm(
    record_id: Annotated[int, typer.Argument(help="Record id.")],
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Don't ask for confirmation.")] = False,
) -> None:
    """Delete a record with its occurrences and fixes."""
    if not yes and sys.stdin.isatty():
        typer.confirm(f"delete record #{record_id}?", abort=True)
    with open_store() as store:
        deleted = store.delete(record_id)
    if not deleted:
        _say(f"no record #{record_id}")
        raise typer.Exit(1)
    typer.echo(f"deleted record #{record_id}")


def _read_error(text: str) -> str:
    """Return ``text``, or stdin when ``text`` is ``-``."""
    if text == "-":
        return sys.stdin.read()
    return text


@app.command()
def search(
    error: Annotated[str, typer.Argument(help="Error text, or - to read stdin.")],
    k: Annotated[int, typer.Option("--k", "-k", help="Number of results.")] = 5,
    mode: Annotated[str, typer.Option(help=f"One of: {', '.join(MODES)}.")] = "hybrid",
    language: Annotated[str | None, typer.Option(help="Filter by language.")] = None,
    library: Annotated[str | None, typer.Option(help="Filter by library.")] = None,
    project: Annotated[str | None, typer.Option(help="Filter by project.")] = None,
    source: Annotated[str | None, typer.Option(help="Filter by source.")] = None,
    status: Annotated[str | None, typer.Option(help="Filter by status.")] = None,
) -> None:
    """Find past errors and knowledge-base entries similar to ERROR."""
    if mode not in MODES:
        _say(f"unknown mode {mode!r}; choose one of {', '.join(MODES)}")
        raise typer.Exit(2)
    text = _read_error(error)
    filters = SearchFilters(language, library, project, source, status)
    with open_store() as store:
        hits = build_retriever(store).search(text, k=k, mode=mode, filters=filters)  # type: ignore[arg-type]
    if not hits:
        typer.echo("no similar records")
        return
    for h in hits:
        r = h.record
        tag = "EXACT" if h.exact else f"{h.confidence:.2f} "
        mark = "fixed" if r.status == Status.RESOLVED else "open "
        typer.echo(f"#{r.id:<5} {tag} {mark} {r.source:<13} {r.headline[:80]}")
        summary = _fix_summary(r)
        if summary:
            typer.echo(f"        fixed {summary}")
        elif r.url:
            typer.echo(f"        {r.url}")


@app.command()
def index() -> None:
    """Embed new or changed records (dense index). BM25 is always up to date."""
    with open_store() as store:
        n = build_retriever(store).sync()
    typer.echo(f"embedded {n} record(s)")


@app.command()
def ingest(
    path: Annotated[Path, typer.Argument(help="JSON or JSON Lines knowledge file.")],
    source: Annotated[
        str, typer.Option("--source", "-s", help="stackoverflow or github")
    ] = "stackoverflow",
    prune: Annotated[
        bool, typer.Option("--prune", help="Delete documents of this source missing from the file.")
    ] = False,
    no_index: Annotated[
        bool, typer.Option("--no-index", help="Skip embedding the new documents.")
    ] = False,
) -> None:
    """Ingest an external knowledge base file (redacted, deduplicated, incremental)."""
    from steb.ingest.external import ingest_documents, load_external_documents

    try:
        documents = load_external_documents(path)
        with open_store() as store:
            result = ingest_documents(store, source, documents, prune=prune)
            embedded = 0 if no_index else build_retriever(store).sync()
    except (FileNotFoundError, ValueError) as exc:
        typer.echo(f"steb: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(
        f"{source}: {result.inserted} inserted, {result.updated} updated, "
        f"{result.unchanged} unchanged, {result.deleted} deleted; embedded {embedded}"
    )


@app.command()
def ask(
    error: Annotated[str, typer.Argument(help="Error text, or - to read stdin.")],
    via_mcp: Annotated[
        bool, typer.Option("--via-mcp", help="Call the tools through the steb MCP server.")
    ] = False,
    no_llm: Annotated[bool, typer.Option("--no-llm", help="Extractive answer, no LLM.")] = False,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Show the agent trace.")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Print the full result as JSON.")] = False,
) -> None:
    """Ask steb how ERROR was fixed before (cited answer, or an honest abstention)."""
    import json
    from dataclasses import asdict

    from steb.agent.backend import InProcessBackend, MCPBackend
    from steb.agent.graph import StebAgent

    text = _read_error(error)
    if not text.strip():
        _say("no error text given")
        raise typer.Exit(2)
    if via_mcp:
        agent = StebAgent(MCPBackend(), use_llm=not no_llm)
        result = agent.run(text)
    else:
        with open_store() as store:
            from steb.mcp_server.tools import StebTools

            agent = StebAgent(InProcessBackend(StebTools(store)), use_llm=not no_llm)
            result = agent.run(text)
    if as_json:
        typer.echo(json.dumps(asdict(result), indent=2, ensure_ascii=False, default=str))
        return
    typer.echo(result.answer)
    if result.citations:
        typer.echo("\nSources:")
        for c in result.citations:
            commit = f"commit {c['commit'][:10]}" if c.get("commit") else ""
            extra = " ".join(x for x in (commit, c.get("url") or "") if x)
            head = (c.get("headline") or "")[:70]
            typer.echo(f"  [#{c['record_id']}] {head} {extra}".rstrip())
    if verbose:
        typer.echo(f"\n[{result.backend} | {result.llm} | {result.latency_s}s]")
        for line in result.trace:
            typer.echo(f"  - {line}")
        if agent.llm_error:
            typer.echo(f"  ! LLM: {agent.llm_error}")
