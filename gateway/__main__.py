"""Small CLI: python -m gateway serve | check."""

import argparse
import subprocess
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="gateway",
        description="OpenAI-compatible multi-backend LLM Gateway",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    serve = commands.add_parser("serve", help="Start the FastAPI gateway")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--reload", action="store_true", help="Development only")

    checks = commands.add_parser("check", help="Run the pytest suite")
    checks.add_argument("--coverage", action="store_true")

    args = parser.parse_args(argv)

    if args.command == "serve":
        if not 1 <= args.port <= 65535:
            parser.error("--port must be between 1 and 65535")

        import uvicorn

        uvicorn.run(
            "gateway.main:app",
            host=args.host,
            port=args.port,
            reload=args.reload,
        )
        return 0

    command = [sys.executable, "-m", "pytest", "-q"]
    if args.coverage:
        command.extend(
            [
                "--cov=gateway",
                "--cov-report=term-missing:skip-covered",
                "--cov-report=xml",
                "--cov-fail-under=70",
            ]
        )
    return subprocess.call(command)


if __name__ == "__main__":
    raise SystemExit(main())
