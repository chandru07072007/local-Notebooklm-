"""Rich Command-Line Interface for Local and Reverse-Engineered NotebookLM."""
import sys
import typer
import click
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


@app.command("learning")
def learning(notebook_id: str = typer.Argument(..., help="Local notebook ID")):
    """Show this notebook's local retrieval feedback summary."""
    if not client.local.get_notebook(notebook_id):
        raise typer.BadParameter("Local notebook not found")
    stats = client.learning_stats(notebook_id)
    status = "enabled" if stats["enabled"] else "paused"
    console.print(f"Learning {status} | Rated answers: {stats['total']} | Helpful: {stats['helpful']}")
    console.print(f"Most successful strategy: {stats['best_strategy'] or 'No positive ratings yet'}")


@app.command("ask")
def ask(
    notebook_id: str = typer.Argument(..., help="Notebook ID to query"),
    question: str = typer.Argument(..., help="Question to ask based on notebook sources"),
    rate: bool = typer.Option(False, "--rate", help="Offer to rate the answer after it is displayed"),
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
        if rate and answer.learning:
            vote = typer.prompt("Helpful? [y/n/skip]", default="skip").strip().lower()
            if vote in ("y", "yes", "n", "no"):
                client.record_feedback(answer, vote in ("y", "yes"))
                console.print("Feedback saved.")
        elif rate:
            console.print("Rating unavailable for this answer.")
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


@app.command("storyboard")
def storyboard(
    notebook_id: str = typer.Argument(..., help="Notebook ID to generate 3 critiqued narrative angles"),
    topic: str = typer.Option("", "--topic", "-t", help="Optional focus topic"),
):
    """Generates and critiques 3 distinct narrative angles for deck storyboarding."""
    try:
        console.print(f"[cyan]Storyboarding 3 narrative angles for notebook '{notebook_id}'...[/cyan]")
        with console.status("[cyan]Generating & critiquing angles...[/cyan]"):
            angles = client.generate_storyboards(notebook_id, topic=topic)
        for idx, angle in enumerate(angles, start=1):
            badge = " [bold green][RECOMMENDED][/bold green]" if angle.recommended else ""
            body = (
                f"[bold]{angle.hook}[/bold]\n"
                f"[dim]Audience: {angle.audience}[/dim]\n\n"
                + "\n".join(f"  {i}. {beat}" for i, beat in enumerate(angle.arc, start=1))
                + f"\n\n[green]✓ Strength:[/green] {angle.strength}\n"
                + f"[yellow]⚠ Watch-out:[/yellow] {angle.risk}"
            )
            console.print(Panel(body, title=f"Angle {idx}: {angle.title}{badge}", border_style="magenta"))
    except Exception as e:
        console.print(f"[red]Error generating storyboards: {e}[/red]")


@app.command("slides")
def slides(
    notebook_id: str = typer.Argument(..., help="Notebook ID to generate a Slide Deck for"),
    count: int = typer.Option(7, "--slides", "-n", help="Number of slides (4-12)"),
    topic: str = typer.Option("", "--topic", "-t", help="Optional focus topic for the slide deck"),
    theme: str = typer.Option("midnight_plum", "--theme", help="Brand theme id (midnight_plum, executive_slate, emerald_research, minimal_ivory)"),
    tight: bool = typer.Option(True, "--tight/--full", help="Condense bullets to <=6 words for scannability"),
    html_out: Optional[str] = typer.Option(None, "--html", help="Export standalone HTML presentation path"),
    pptx_out: Optional[str] = typer.Option(None, "--pptx", help="Export editable PowerPoint (.pptx) path"),
    pdf_out: Optional[str] = typer.Option(None, "--pdf", help="Export formatted PDF presentation path"),
):
    """Generates a grounded AI Slide Deck from notebook sources."""
    try:
        console.print(f"[cyan]Generating {count}-slide deck ({theme}) for notebook '{notebook_id}'...[/cyan]")
        with console.status("[cyan]Designing slides, diagrams, and speaker notes...[/cyan]"):
            deck = client.generate_slide_deck(
                notebook_id,
                slide_count=count,
                topic=topic,
                theme_id=theme,
                concise_bullets=tight,
            )

        table = Table(title=f"{deck.title}  [Theme: {deck.theme_id}]", border_style="magenta")
        table.add_column("#", style="bold cyan", width=4)
        table.add_column("Layout", style="magenta", width=11)
        table.add_column("Slide Title", style="bold white")
        table.add_column("Bullets / Diagram", style="dim")

        for slide in deck.slides:
            preview = "; ".join(slide.bullets[:2])
            if slide.diagram and slide.diagram.nodes:
                preview = f"[Diagram: {len(slide.diagram.nodes)} nodes] " + preview
            table.add_row(str(slide.index), slide.layout, slide.title, preview)
        console.print(table)

        if html_out:
            from pathlib import Path
            saved_path = client.export_slide_deck_html(deck, output_path=Path(html_out))
            console.print(f"[green][OK] Exported HTML slides to:[/green] [bold]{saved_path}[/bold]")
        if pptx_out:
            from pathlib import Path
            saved_pptx = client.export_slide_deck_pptx(deck, output_path=Path(pptx_out))
            console.print(f"[green][OK] Exported PPTX slides to:[/green] [bold]{saved_pptx}[/bold]")
        if pdf_out:
            from pathlib import Path
            saved_pdf = client.export_slide_deck_pdf(deck, output_path=Path(pdf_out))
            console.print(f"[green][OK] Exported PDF slides to:[/green] [bold]{saved_pdf}[/bold]")
    except Exception as e:
        console.print(f"[red]Error generating slide deck: {e}[/red]")


@app.command("study-guide")
def study_guide(
    notebook_id: str = typer.Argument(..., help="Notebook ID to generate a Studio note for"),
    kind: str = typer.Option("study_guide", "--kind", "-k", help="One of: study_guide, briefing, faq"),
    pdf_out: Optional[str] = typer.Option(None, "--pdf", help="Download Study Guide / Briefing as PDF"),
):
    """Generates a Study Guide, Executive Briefing, or FAQ from notebook sources."""
    try:
        console.print(f"[cyan]Generating {kind.replace('_', ' ')} for notebook '{notebook_id}'...[/cyan]")
        with console.status("[cyan]Synthesizing grounded Markdown...[/cyan]"):
            note = client.generate_studio_note(notebook_id, kind=kind)
        console.print(Panel(Markdown(note.content_markdown), title=note.title, border_style="magenta"))
        if pdf_out:
            from pathlib import Path
            saved_pdf = client.export_studio_note_pdf(note, output_path=Path(pdf_out))
            console.print(f"[green][OK] Saved PDF to:[/green] [bold]{saved_pdf}[/bold]")
    except Exception as e:
        console.print(f"[red]Error generating studio note: {e}[/red]")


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


@app.command("study")
def study(notebook_id: str, kind: str = "card", count: int = 10, model: str = "Auto",
          topic: str = "", source: Optional[str] = None, level: str = "Adaptive",
          instructions: str = "", export: Optional[str] = None, play: bool = False):
    """Study with --kind card, choice, boolean, blank, matching or mixed."""
    try:
        deck = client.study.generate(notebook_id, kind=kind, count=count, model=model,
                                     topic=topic, sources=[source] if source else None,
                                     level=level.title(), instructions=instructions)
        typer.echo(f"Saved {len(deck.items)} items: {deck.title} ({deck.id})")
        if deck.notice:
            typer.echo(deck.notice)
        if export:
            deck.export(export)
        while play and deck.current:
            item = deck.current
            typer.echo(item.question)
            for index, option in enumerate(item.options, 1):
                typer.echo(f"{index}. {option}")
            if item.kind == "card":
                typer.prompt("Press Enter to reveal", default="", show_default=False)
                typer.echo(item.answers[0])
                ok = typer.confirm("Got it?")
                deck.submit(["Got it" if ok else "Missed"], ok)
            else:
                if item.kind == "blank":
                    values = [typer.prompt("Missing word or phrase").strip()]
                    while not values[0]:
                        values = [typer.prompt("Enter an answer").strip()]
                else:
                    values = []
                    for term in item.terms or ["Select one option"]:
                        pick = typer.prompt(term, type=click.IntRange(1, len(item.options)))
                        while item.options[pick - 1] in values:
                            pick = typer.prompt("Select an unused option", type=click.IntRange(1, len(item.options)))
                        values.append(item.options[pick - 1])
                typer.echo("Correct (+1)" if deck.submit(values) else "Incorrect (0). Answer: " + item.answer_text())
            client.study.storage.save_study(deck)
            typer.echo(f"{item.explanation}\n{item.source}: {item.quote}")
        if play:
            typer.echo(f"Score: {sum(deck.results)}/{len(deck.results)}")
    except (OSError, ValueError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1)


def main():
    app()


if __name__ == "__main__":
    main()
