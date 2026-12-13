"""CLI entrypoint for WhatsApp AI Concierge (`--mode cli`, `--mode server`, `--seed-catalog`)."""

from __future__ import annotations

import argparse
from pathlib import Path

import uvicorn

from adapters.console_simulator import ConsoleSimulatorAdapter
from api.webhook_server import create_app
from config import Settings
from core.ai_engine import ConversationalAIEngine
from core.catalog_manager import CatalogManager
from core.database import DatabaseManager
from core.orchestrator import MessageOrchestrator, SlidingWindowRateLimiter
from utils.logger import setup_logger


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="WhatsApp AI Concierge — Motor Modular de Atención al Cliente y Ventas",
    )
    parser.add_argument(
        "--mode",
        choices=("cli", "server"),
        default="cli",
        help="Modo de ejecución: 'cli' (simulador interactivo) o 'server' (FastAPI webhook).",
    )
    parser.add_argument(
        "--seed-catalog",
        action="store_true",
        help="Inicializa SQLite y carga/actualiza el catálogo de demostración y FAQs.",
    )
    parser.add_argument(
        "--catalog-file",
        type=str,
        default=None,
        help="Ruta opcional a un archivo JSON de catálogo personalizado.",
    )
    parser.add_argument(
        "--user-id",
        type=str,
        default="+15550100100",
        help="Número o identificador simulado del cliente en modo CLI.",
    )
    parser.add_argument(
        "--customer-name",
        type=str,
        default="Cliente Demo",
        help="Nombre del cliente simulado en modo CLI.",
    )
    parser.add_argument(
        "--host",
        type=str,
        default=None,
        help="Host para el servidor FastAPI en modo server.",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="Puerto para el servidor FastAPI en modo server.",
    )
    return parser


def run_seed_catalog(settings: Settings, catalog_file: str | None = None) -> None:
    """Seed the SQLite catalog from JSON and print a concise summary."""
    target_file = Path(catalog_file) if catalog_file else Path(settings.sample_catalog_path)
    db = DatabaseManager(settings.db_path)
    try:
        catalog = CatalogManager(db, currency=settings.currency)
        counts = catalog.load_from_json(target_file)
        print(
            f"✅ Catálogo cargado correctamente en '{settings.db_path}': "
            f"{counts['products']} productos y {counts['faqs']} FAQs."
        )
    finally:
        db.close()


def run_cli_mode(settings: Settings, user_id: str, customer_name: str, catalog_file: str | None = None) -> None:
    """Launch the interactive terminal simulator with zero external dependencies."""
    logger = setup_logger(
        name="whatsapp_concierge.cli",
        log_dir=settings.log_dir,
        level=settings.log_level,
        enable_console=False,
    )
    db = DatabaseManager(settings.db_path)
    try:
        catalog = CatalogManager(db, currency=settings.currency)
        target_file = Path(catalog_file) if catalog_file else Path(settings.sample_catalog_path)
        catalog.ensure_seeded(target_file)

        ai_engine = ConversationalAIEngine(
            catalog_manager=catalog,
            api_key=settings.gemini_api_key,
            model_name=settings.gemini_model,
            business_name=settings.business_name,
            currency=settings.currency,
            max_output_tokens=settings.gemini_max_output_tokens,
            logger=logger,
        )
        rate_limiter = SlidingWindowRateLimiter(
            max_messages=settings.rate_limit_max_messages,
            window_seconds=settings.rate_limit_window_seconds,
        )
        orchestrator = MessageOrchestrator(
            db=db,
            catalog_manager=catalog,
            ai_engine=ai_engine,
            handoff_keywords=settings.handoff_keywords,
            rate_limiter=rate_limiter,
            history_window_size=settings.history_window_size,
            logger=logger,
        )
        simulator = ConsoleSimulatorAdapter(user_id=user_id, customer_name=customer_name)
        simulator.run_interactive_loop(orchestrator)
    finally:
        db.close()


def run_server_mode(settings: Settings, host: str | None = None, port: int | None = None) -> None:
    """Launch the FastAPI webhook server using Uvicorn."""
    app = create_app(settings=settings)
    uvicorn.run(
        app,
        host=host or settings.api_host,
        port=port or settings.api_port,
        log_level=settings.log_level.lower(),
    )


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    settings = Settings.from_env()

    if args.seed_catalog:
        run_seed_catalog(settings, catalog_file=args.catalog_file)
        return

    if args.mode == "server":
        run_server_mode(settings, host=args.host, port=args.port)
    else:
        run_cli_mode(
            settings,
            user_id=args.user_id,
            customer_name=args.customer_name,
            catalog_file=args.catalog_file,
        )


if __name__ == "__main__":
    main()
