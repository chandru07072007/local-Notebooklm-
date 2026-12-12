"""Rich Command-Line Interface for Local and Reverse-Engineered NotebookLM."""
import sys
import typer
from typing import Optional
from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.markdown import Markdown
from local_notebook.hybrid import HybridClient
from local_notebook.local.bootstrap import run_auto_setup
from local_notebook.models import ChatTurn
from local_notebook.google.auth import GoogleAuthManager
from local_notebook.config import DB_PATH, SESSION_PATH

# Safe cross-platform UTF-8 reconfiguration
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

app = typer.Typer(
    name="local-notebook",
    help="Hybrid Local & Reverse-Engineered Google NotebookLM CLI",
    add_completion=False
)
source_app = typer.Typer(name="source", help="Manage notebook sources")
app.add_typer(source_app, name="source")

console = Console()
client = HybridClient()


@app.command("status")
def status():
    """Displays authentication and system status."""
    auth = GoogleAuthManager()
    is_google_auth = auth.is_authenticated()
    
    table = Table(title="NotebookLM System Status", border_style="cyan")
    table.add_column("Component", style="bold")
    table.add_column("Status / Path", style="green" if is_google_auth else "yellow")

    table.add_row("Local Database", str(DB_PATH))
    table.add_row("Google Session", str(SESSION_PATH))
    table.add_row(
        "Google Auth",
        "[bold green]Authenticated[/bold green]" if is_google_auth else "[bold yellow]Not Authenticated (Local mode only)[/bold yellow]"
    )
    console.print(table)


@app.command("setup")
def setup():
    """Checks and automatically installs SQLite DB, Ollama runtime, and AI models."""
    def _on_progress(event: dict) -> None:
        log_msg = event.get("log")
        if not log_msg:
            return
        level = event.get("level", "info")
        color = {"cmd": "cyan", "ok": "green", "warn": "yellow", "err": "red"}.get(level, "white")
        console.print(f"[{color}]{log_msg}[/{color}]")

    report = run_auto_setup(on_progress=_on_progress)
    if not report.all_ready:
        raise typer.Exit(code=1)


@app.command("login")
def login(
    cookie_string: Optional[str] = typer.Option(None, "--cookie-string", "-s", help="Raw Cookie header string"),
    cookie_file: Optional[str] = typer.Option(None, "--file", "-f", help="Path to JSON file containing cookies"),
    browser: bool = typer.Option(False, "--browser", "-b", help="Launch browser window to log in via Playwright")
):
    """Authenticates with Google NotebookLM session."""
    auth = GoogleAuthManager()

    if cookie_string:
        auth.import_from_cookie_string(cookie_string)
        console.print("[green][OK] Successfully saved Google session cookies from string.[/green]")
        return

    if cookie_file:
        auth.import_from_file(cookie_file)
        console.print(f"[green][OK] Successfully imported cookies from {cookie_file}.[/green]")
        return

    if browser:
        console.print("[cyan]Launching browser for Google login...[/cyan]")
        try:
            auth.launch_browser_login()
            console.print("[green][OK] Login successful! Session cookies captured.[/green]")
        except Exception as e:
            console.print(f"[red]Error launching browser login: {e}[/red]")
        return

    console.print(
        "[yellow]Please provide authentication via one of the following options:[/yellow]\n"
        "  1. [bold]local-notebook login --browser[/bold] (interactive browser window)\n"
        "  2. [bold]local-notebook login --cookie-string 'SID=...; HSID=...'[/bold]\n"
        "  3. [bold]local-notebook login --file cookies.json[/bold]"
    )


@app.command("create")
def create(
    title: str = typer.Argument(..., help="Title of the notebook"),
    description: str = typer.Option("", "--desc", "-d", help="Optional description"),
    backend: str = typer.Option("local", "--backend", "-b", help="Backend: 'local' or 'google'")
):
    """Creates a new notebook."""
    try:
        nb = client.create_notebook(title=title, description=description, backend=backend)
        console.print(f"[green][OK] Created notebook '{nb.title}' with ID: [bold]{nb.id}[/bold] (Backend: {nb.backend})[/green]")
    except Exception as e:
        console.print(f"[red]Failed to create notebook: {e}[/red]")


@app.command("list")
def list_notebooks(
    backend: str = typer.Option("all", "--backend", "-b", help="Backend: 'all', 'local', or 'google'")
):
    """Lists notebooks."""
    notebooks = client.list_notebooks(backend=backend)
    if not notebooks:
        console.print("[yellow]No notebooks found. Create one with 'local-notebook create <title>'.[/yellow]")
        return

    table = Table(title="Notebooks", border_style="cyan")
    table.add_column("ID", style="bold cyan")
    table.add_column("Title", style="bold white")
    table.add_column("Backend", style="magenta")
    table.add_column("Sources", justify="right", style="green")
    table.add_column("Created", style="dim")

    for nb in notebooks:
        table.add_row(
            nb.id,
            nb.title,
            nb.backend.capitalize(),
            str(nb.source_count),
            nb.created_at.strftime("%Y-%m-%d %H:%M")
        )

    console.print(table)


@app.command("delete")
def delete(
    notebook_id: str = typer.Argument(..., help="Notebook ID to delete"),
    backend: str = typer.Option("local", "--backend", "-b", help="Backend: 'local' or 'google'")
):
    """Deletes a notebook."""
    success = client.delete_notebook(notebook_id, backend=backend)
    if success:
        console.print(f"[green][OK] Notebook '{notebook_id}' deleted.[/green]")
    else:
        console.print(f"[red]Notebook '{notebook_id}' not found.[/red]")


@source_app.command("add")
def source_add(
    notebook_id: str = typer.Argument(..., help="Target notebook ID"),
    path_or_url: str = typer.Argument(..., help="File path (PDF, TXT, MD) or URL to add")
):
    """Adds a source document or URL to a notebook."""
    try:
        with console.status("[cyan]Parsing and indexing source...[/cyan]"):
            source = client.add_source(notebook_id, path_or_url)
        console.print(
            f"[green][OK] Added source '[bold]{source.title}[/bold]' ({source.char_count} chars) to notebook {notebook_id}.[/green]"
        )
    except Exception as e:
        console.print(f"[red]Error adding source: {e}[/red]")


@source_app.command("list")
def source_list(
    notebook_id: str = typer.Argument(..., help="Notebook ID")
):
    """Lists all sources in a notebook."""
    sources = client.local.list_sources(notebook_id)
    if not sources:
        console.print(f"[yellow]No sources in notebook '{notebook_id}'.[/yellow]")
        return

    table = Table(title=f"Sources for Notebook {notebook_id}", border_style="cyan")
    table.add_column("ID", style="bold cyan")
    table.add_column("Title", style="bold white")
    table.add_column("Type", style="magenta")
    table.add_column("Size (chars)", justify="right", style="green")
    table.add_column("Added", style="dim")

    for s in sources:
        table.add_row(
            s.id,
            s.title,
            s.source_type.upper(),
            str(s.char_count),
            s.created_at.strftime("%Y-%m-%d %H:%M")
        )
    console.print(table)


@app.command("ask")
def ask(
    notebook_id: str = typer.Argument(..., help="Notebook ID to query"),
    question: str = typer.Argument(..., help="Question to ask based on notebook sources"),
    backend: str = typer.Option("local", "--backend", "-b", help="Backend: 'local' or 'google'")
):
    """Queries notebook with grounded answers and inline citations."""
    try:
        with console.status(f"[cyan]Analyzing sources and formulating grounded answer ({backend})...[/cyan]"):
            answer = client.query(notebook_id, question, backend=backend)

        console.print()
        console.print(Panel(
            Markdown(answer.content),
            title=f"[bold cyan]NotebookLM Answer ({answer.backend.capitalize()})[/bold cyan]",
            border_style="green"
        ))

        if answer.citations:
            console.print("\n[bold cyan]Citations & Grounded Sources:[/bold cyan]")
            for cite in answer.citations:
                page_str = f" (Page {cite.page_number})" if cite.page_number else ""
                console.print(
                    f"  [bold yellow][{cite.number}][/bold yellow] [bold white]{cite.source_title}[/bold white]{page_str}: "
                    f"[dim]\"{cite.snippet.strip()}\"[/dim]"
                )
            console.print()
    except Exception as e:
        console.print(f"[red]Error during query: {e}[/red]")


@app.command("chat")
def chat(
    notebook_id: str = typer.Argument(..., help="Notebook ID for interactive chat"),
    backend: str = typer.Option("local", "--backend", "-b", help="Backend: 'local' or 'google'")
):
    """Starts an interactive grounded chat session with the notebook."""
    nb = client.get_notebook(notebook_id, backend=backend)
    title = nb.title if nb else notebook_id
    console.print(f"[bold cyan]Starting interactive chat with notebook: '{title}' ({backend})[/bold cyan]")
    console.print("[dim]Type 'clear' to reset chat history, or 'exit', 'quit', or 'q' to end session.[/dim]\n")
    history: list[ChatTurn] = []

    while True:
        try:
            query = console.input("[bold green]You > [/bold green]").strip()
            if not query:
                continue
            if query.lower() in ("exit", "quit", "q"):
                console.print("[cyan]Exiting chat session. Goodbye![/cyan]")
                break
            if query.lower() in ("clear", "/clear"):
                history.clear()
                console.print("[dim]Chat history cleared.[/dim]\n")
                continue

            with console.status("[cyan]Grounding answer in sources...[/cyan]"):
                answer = client.query(notebook_id, query, backend=backend, history=history)

            history.append(ChatTurn(role="user", content=query))
            history.append(ChatTurn(role="assistant", content=answer.content))

            console.print()
            console.print(Panel(
                Markdown(answer.content),
                title="NotebookLM Response",
                border_style="cyan"
            ))

            if answer.citations:
                for cite in answer.citations:
                    page_str = f" (Page {cite.page_number})" if cite.page_number else ""
                    console.print(
                        f"  [yellow][{cite.number}][/yellow] [white]{cite.source_title}[/white]{page_str}: "
                        f"[dim]\"{cite.snippet.strip()}\"[/dim]"
                    )
            console.print()
        except (KeyboardInterrupt, EOFError):
            console.print("\n[cyan]Session ended.[/cyan]")
            break


@app.command("podcast")
def podcast(
    notebook_id: str = typer.Argument(..., help="Notebook ID to generate Audio Overview for"),
    output: Optional[str] = typer.Option(None, "--output", "-o", help="Custom output MP3 filename"),
    backend: str = typer.Option("local", "--backend", "-b", help="Backend: 'local' or 'google'")
):
    """Generates a two-host Audio Overview (Podcast) from notebook sources."""
    try:
        console.print(f"[cyan]Generating Audio Overview for notebook '{notebook_id}' ({backend})...[/cyan]")
        with console.status("[cyan]Synthesizing conversational banter and neural audio...[/cyan]"):
            result = client.generate_podcast(notebook_id, backend=backend, output_path=output)

        if isinstance(result, dict):
            console.print(f"[green][OK] Google Audio Overview generation triggered: {result}[/green]")
            return

        console.print(f"\n[bold green][OK] Audio Overview Episode Generated: {result.title}[/bold green]\n")
        
        # Display transcript banter
        for turn in result.transcript:
            speaker_color = "cyan" if turn.speaker == "Host 1" else "yellow"
            console.print(f"[{speaker_color}][bold]{turn.speaker}:[/bold] {turn.text}[/{speaker_color}]\n")

        if result.audio_path:
            console.print(f"[bold green][Audio] Audio saved to:[/bold green] [bold white]{result.audio_path}[/bold white]")
        else:
            console.print("[yellow]Notice: Audio synthesis was skipped or completed without audio file output.[/yellow]")

    except Exception as e:
        console.print(f"[red]Error generating podcast: {e}[/red]")


@app.command("sync")
def sync_notebook(
    notebook_id: str = typer.Argument(..., help="Google Notebook ID to sync locally")
):
    """Synchronizes a Google Notebook into local storage."""
    try:
        with console.status("[cyan]Syncing Google notebook to local storage...[/cyan]"):
            local_nb = client.sync_to_local(notebook_id)
        console.print(f"[green][OK] Successfully mirrored Google notebook to local ID: [bold]{local_nb.id}[/bold][/green]")
    except Exception as e:
        console.print(f"[red]Error syncing notebook: {e}[/red]")


def main():
    app()


if __name__ == "__main__":
    main()
