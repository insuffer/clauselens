"""Allow ``python -m clauselens`` to invoke the Typer CLI."""

from .cli import app

if __name__ == "__main__":
    app()
