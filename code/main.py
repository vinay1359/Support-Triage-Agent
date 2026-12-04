"""
Stage 5: Main Entry Point

Command-line interface and batch processing orchestration.

Key Features:
- Comprehensive CLI with subcommands for indexing, batch processing, single ticket testing
- Progress tracking with rich terminal output
- Incremental CSV writing for fault tolerance (saves every 10 tickets)
- Detailed summary statistics and reporting
- Support for both sample and full dataset processing
- Automatic API key detection and provider selection

This module serves as the primary user interface, coordinating between
index building, ticket processing, and result output. Implements defensive
programming with incremental saves to prevent data loss during long batch runs.
"""

import os
import sys
import argparse
import csv
from pathlib import Path
from tempfile import NamedTemporaryFile

import pandas as pd
from dotenv import load_dotenv

# Rich for beautiful terminal output
from rich.console import Console
from rich.panel import Panel
from rich.text import Text
from rich.table import Table
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, TaskProgressColumn

# Initialize Rich console
console = Console()

APP_DIR = Path(__file__).resolve().parent
REPO_ROOT = APP_DIR.parent
DEFAULT_INPUT = REPO_ROOT / "support_tickets" / "support_tickets.csv"
DEFAULT_OUTPUT = REPO_ROOT / "support_tickets" / "output.csv"
SAMPLE_INPUT = REPO_ROOT / "support_tickets" / "sample_support_tickets.csv"
SAMPLE_OUTPUT = REPO_ROOT / "support_tickets" / "sample_output.csv"


CSV_FORMULA_PREFIXES = ("=", "+", "-", "@")
OUTPUT_COLUMNS = ("status", "product_area", "response", "justification", "request_type")


def sanitize_csv_cell(value):
    """Prevent spreadsheet apps from interpreting exported text as formulas."""
    if isinstance(value, str) and value.lstrip().startswith(CSV_FORMULA_PREFIXES):
        return "'" + value
    return value


def sanitize_output_rows(results: list) -> pd.DataFrame:
    """Build a CSV-safe DataFrame from result rows."""
    output_df = pd.DataFrame(results, columns=OUTPUT_COLUMNS)
    return output_df.apply(lambda column: column.map(sanitize_csv_cell))


def read_ticket_csv(path: Path) -> pd.DataFrame:
    """Validate the complete import before initializing models or writing output."""
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        headers = next(reader, [])
        if "Issue" not in headers:
            raise ValueError("CSV requires an Issue column; Subject and Company are optional.")
        if len(set(headers)) != len(headers) or any(not name.strip() for name in headers):
            raise ValueError("CSV headers must be unique and nonblank.")
        rows = []
        for row in reader:
            if not row:
                continue
            if len(row) != len(headers):
                raise ValueError(f"CSV row ending at line {reader.line_num} has the wrong number of columns.")
            rows.append(row)
    if not rows:
        raise ValueError("CSV must contain at least one ticket.")
    return pd.DataFrame(rows, columns=headers, dtype=str)


def write_output_atomic(results: list, output_path: Path):
    """Replace a checkpoint only after its complete CSV has reached disk."""
    temporary = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="", dir=output_path.parent,
            prefix=f".{output_path.name}.", suffix=".tmp", delete=False
        ) as stream:
            temporary = Path(stream.name)
            sanitize_output_rows(results).to_csv(stream, index=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, output_path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def print_banner():
    """Print application banner at startup."""
    banner_text = Text()
    banner_text.append("Support Triage Agent", style="bold cyan")
    banner_text.append("\n", style="bold")
    banner_text.append("Multi-Domain Support Ticket Intelligence", style="dim")
    
    console.print(Panel(
        banner_text,
        border_style="cyan",
        subtitle="Supports: Claude, Groq, OpenRouter, Gemini, OpenAI, or Local (No API)"
    ))
    console.print()


def check_api_key() -> bool:
    """Check if at least one LLM API key is configured."""
    has_claude = os.environ.get("ANTHROPIC_API_KEY")
    has_groq = os.environ.get("GROQ_API_KEY")
    has_openrouter = os.environ.get("OPENROUTER_API_KEY")
    has_openai = os.environ.get("OPENAI_API_KEY")
    has_gemini = os.environ.get("GEMINI_API_KEY")

    if not any([has_claude, has_groq, has_openrouter, has_openai, has_gemini]):
        console.print("[bold red]Error: No LLM API key found![/bold red]")
        console.print("\nSet at least one of these environment variables:")
        console.print("  [dim]ANTHROPIC_API_KEY[/dim] - Claude (most reliable)")
        console.print("  [dim]GROQ_API_KEY[/dim] - Groq (free tier available)")
        console.print("  [dim]OPENROUTER_API_KEY[/dim] - OpenRouter (free/community models available)")
        console.print("  [dim]GEMINI_API_KEY[/dim] - Gemini (free tier available)")
        console.print("  [dim]OPENAI_API_KEY[/dim] - GPT-4/GPT-3.5")
        console.print("\nGet free keys:")
        console.print("  Claude: [cyan]https://console.anthropic.com/[/cyan]")
        console.print("  Groq: [cyan]https://console.groq.com/keys[/cyan]")
        console.print("  OpenRouter: [cyan]https://openrouter.ai/keys[/cyan]")
        console.print("  Gemini: [cyan]https://aistudio.google.com/app/apikey[/cyan]")
        console.print("  OpenAI: [cyan]https://platform.openai.com/api-keys[/cyan]")
        console.print("\nOr use [bold]--no-context[/bold] to skip LLM (runs locally)")
        return False
    return True


def run_indexer(force: bool = False, skip_context: bool = False, provider: str = None):
    """Build or rebuild the search index."""
    if skip_context:
        console.print("[bold cyan]Building Search Index (without context generation)...[/bold cyan]")
        console.print("Using raw chunks. Remove --no-context to enable LLM context generation.\n")
    else:
        provider_str = f" using {provider}" if provider else " (auto-select)"
        console.print(f"[bold cyan]Building Search Index{provider_str}...[/bold cyan]")
        console.print("Supports: Claude, Groq, OpenRouter, Gemini, OpenAI\n")

    try:
        from indexer import ContextualIndexer

        indexer = ContextualIndexer(skip_context=skip_context, preferred_provider=provider)
        collection, bm25, documents = indexer.build_index(force_rebuild=force)

        console.print("\n[bold green]Index built successfully[/bold green]")
        console.print(f"[dim]Total chunks: {len(documents)}[/dim]")
        if indexer.llm_provider:
            console.print(f"[dim]LLM Provider: {indexer.llm_provider.get_provider_name()}[/dim]")

    except Exception as e:
        console.print(f"[bold red]Index build failed: {e}[/bold red]")
        sys.exit(1)


def process_csv(input_path: str, 
                output_path: str,
                sample_mode: bool = False,
                no_context: bool = False,
                provider: str = None):
    """
    Process a CSV file of support tickets.
    
    Args:
        input_path: Path to input CSV
        output_path: Path to output CSV
        sample_mode: Whether processing sample file (for display)
    """
    input_path = Path(input_path).expanduser().resolve()
    output_path = Path(output_path).expanduser().resolve()

    console.print(f"[bold cyan]Processing tickets from: {input_path}[/bold cyan]\n")
    
    # Check if input exists
    if not input_path.exists():
        console.print(f"[bold red]Error: Input file not found: {input_path}[/bold red]")
        sys.exit(1)
    if input_path == output_path or (output_path.exists() and os.path.samefile(input_path, output_path)):
        console.print("[bold red]Error: Input and output must refer to different files.[/bold red]")
        sys.exit(1)
    
    # Read input CSV
    try:
        df = read_ticket_csv(input_path)
        total = len(df)
        console.print(f"Loaded {total} tickets\n")
    except Exception as e:
        console.print(f"Error reading CSV: {e}", style="bold red", markup=False)
        sys.exit(1)
    
    # Initialize agent
    try:
        from agent import TriageAgent

        agent = None
        if any(
            row["Issue"].strip() or row.get("Subject", "").strip()
            for _, row in df.iterrows()
        ):
            agent = TriageAgent(no_context=no_context, preferred_provider=provider)
    except Exception as e:
        console.print(f"[bold red]Error initializing agent: {e}[/bold red]")
        sys.exit(1)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    
    # Prepare results storage
    results = []
    stats = {
        'total': 0,
        'replied': 0,
        'escalated': 0,
        'invalid': 0,
        'errors': 0
    }
    
    # Process with progress bar
    with Progress(
        SpinnerColumn(),
        TextColumn("[bold blue]{task.fields[ticket_info]}"),
        BarColumn(),
        TaskProgressColumn(),
        console=console
    ) as progress:
        
        task = progress.add_task(
            "[cyan]Processing tickets...",
            total=total,
            ticket_info="Starting..."
        )
        
        for idx, row in df.iterrows():
            # Get ticket info
            issue = row["Issue"]
            subject = row.get("Subject", "")
            company = row.get("Company", "") or "None"
            
            # Update progress description
            preview = (issue[:60] + "...") if len(issue) > 60 else issue
            preview = preview.replace("[", "").replace("]", "")  # Clean for rich
            progress.update(task, ticket_info=f"[{idx+1}/{total}] {preview}")
            
            # Process ticket
            try:
                if not issue.strip() and not subject.strip():
                    result = {
                        "status": "escalated",
                        "product_area": "unknown",
                        "response": "Please provide a support question for human review.",
                        "justification": "Ticket issue and subject are blank.",
                        "request_type": "invalid",
                    }
                else:
                    result = agent.process_ticket(issue, subject, company)
                
                # Update stats
                stats['total'] += 1
                if result['status'] == 'replied':
                    stats['replied'] += 1
                else:
                    stats['escalated'] += 1
                
                if result['request_type'] == 'invalid':
                    stats['invalid'] += 1
                
            except Exception as e:
                # Handle errors gracefully
                stats['total'] += 1
                stats['errors'] += 1
                stats['escalated'] += 1
                
                result = {
                    'status': 'escalated',
                    'product_area': 'unknown',
                    'response': 'Processing error',
                    'justification': f'Agent error: {str(e)[:100]}',
                    'request_type': 'invalid'
                }
                console.print(f"[yellow]Warning: Error processing ticket {idx+1}: {e}[/yellow]")
            
            # Store result
            results.append(result)
            
            # Incremental write every 10 tickets
            if (idx + 1) % 10 == 0 or idx == total - 1:
                write_output_atomic(results, output_path)
            
            progress.advance(task)
    
    # Print summary
    console.print("\n")
    print_summary(stats)
    
    console.print(f"\n[bold green]Output written to: {output_path}[/bold green]")


def print_summary(stats: dict):
    """Print a summary table of processing results."""
    table = Table(title="Processing Summary", border_style="cyan")
    
    table.add_column("Metric", style="bold")
    table.add_column("Count", justify="right")
    table.add_column("Percentage", justify="right")
    
    total = stats['total']
    if total > 0:
        table.add_row("Total Tickets", str(total), "100%")
        table.add_row(
            "Replied", 
            str(stats['replied']), 
            f"{stats['replied']/total*100:.1f}%"
        )
        table.add_row(
            "Escalated", 
            str(stats['escalated']), 
            f"{stats['escalated']/total*100:.1f}%"
        )
        table.add_row(
            "Invalid", 
            str(stats['invalid']), 
            f"{stats['invalid']/total*100:.1f}%"
        )
        if stats['errors'] > 0:
            table.add_row(
                "Errors", 
                str(stats['errors']), 
                f"{stats['errors']/total*100:.1f}%",
                style="red"
            )
    
    console.print(table)


def process_single_ticket(ticket_text: str, no_context: bool = False, provider: str = None):
    """Process a single ticket from command line."""
    console.print(f"[bold cyan]Processing single ticket:[/bold cyan]\n")
    console.print(f"[dim]{ticket_text[:100]}...[/dim]\n")
    
    try:
        from agent import TriageAgent

        agent = TriageAgent(no_context=no_context, preferred_provider=provider)
        result = agent.process_ticket(ticket_text, "", "None")
        
        # Print result in a nice panel
        result_text = Text()
        result_text.append(f"Status: ", style="bold")
        status_color = "green" if result['status'] == 'replied' else "yellow"
        result_text.append(f"{result['status']}\n", style=f"bold {status_color}")
        
        result_text.append(f"Product Area: ", style="bold")
        result_text.append(f"{result['product_area']}\n", style="cyan")
        
        result_text.append(f"Request Type: ", style="bold")
        result_text.append(f"{result['request_type']}\n", style="cyan")
        
        result_text.append(f"\nResponse:\n", style="bold")
        result_text.append(result['response'])
        
        result_text.append(f"\n\nJustification: ", style="bold dim")
        result_text.append(result['justification'], style="dim")
        
        console.print(Panel(result_text, border_style="cyan", title="Result"))
        
    except Exception as e:
        console.print(f"[bold red]Error: {e}[/bold red]")
        sys.exit(1)


def main():
    """Main entry point."""
    # Parse arguments
    parser = argparse.ArgumentParser(
        description="Support Triage Agent - Multi-domain ticket intelligence",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python code/main.py --index --no-context
  python code/main.py --sample --no-context
  python code/main.py --run --provider claude
  python code/main.py --ticket "How do I reset my password?" --no-context
        """
    )
    
    operations = parser.add_mutually_exclusive_group()
    operations.add_argument("--index", action="store_true",
                       help="Build/rebuild the search index")
    parser.add_argument("--force", action="store_true",
                       help="Force rebuild even if index exists")
    parser.add_argument("--no-context", action="store_true",
                       help="Run without LLM calls; uses raw chunks for indexing and local heuristics for ticket processing")
    parser.add_argument("--provider", choices=["claude", "groq", "openrouter", "gemini", "openai", "auto"],
                       default="auto", help="LLM provider; an explicit selection never falls back to another provider (default: auto)")
    operations.add_argument("--run", action="store_true",
                       help="Process all tickets from support_tickets.csv")
    operations.add_argument("--sample", action="store_true",
                       help="Process sample tickets (for testing)")
    operations.add_argument("--ticket", type=str,
                       help="Process a single ticket text")
    parser.add_argument("--input", type=str,
                       default=None,
                       help=f"Input CSV path (default: {DEFAULT_INPUT}; sample mode uses {SAMPLE_INPUT})")
    parser.add_argument("--output", type=str,
                       default=None,
                       help=f"Output CSV path (default: {DEFAULT_OUTPUT}; sample mode uses {SAMPLE_OUTPUT})")
    
    args = parser.parse_args()
    
    # Print banner
    print_banner()
    
    # If no arguments, show help
    if not any([args.index, args.run, args.sample, args.ticket]):
        parser.print_help()
        sys.exit(0)

    load_dotenv(APP_DIR / ".env")
    load_dotenv(REPO_ROOT / ".env")
    
    # Check API key for operations that need it
    # Skip check when --no-context is used (runs locally without LLM)
    needs_api_key = not args.no_context and (args.run or args.sample or args.ticket or args.index)
    
    if needs_api_key:
        if not check_api_key():
            sys.exit(1)
    
    # Execute requested operation
    if args.index:
        provider = None if args.provider == "auto" else args.provider
        run_indexer(force=args.force, skip_context=args.no_context, provider=provider)
    
    elif args.run:
        provider = None if args.provider == "auto" else args.provider
        process_csv(
            args.input or str(DEFAULT_INPUT),
            args.output or str(DEFAULT_OUTPUT),
            no_context=args.no_context,
            provider=provider,
        )
    
    elif args.sample:
        provider = None if args.provider == "auto" else args.provider
        process_csv(
            args.input or str(SAMPLE_INPUT),
            args.output or str(SAMPLE_OUTPUT),
            sample_mode=True,
            no_context=args.no_context,
            provider=provider,
        )
    
    elif args.ticket:
        provider = None if args.provider == "auto" else args.provider
        process_single_ticket(args.ticket, no_context=args.no_context, provider=provider)


if __name__ == "__main__":
    main()
