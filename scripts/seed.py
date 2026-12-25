"""Seed script to bootstrap the initial team and API key.

Usage:
    python -m scripts.seed --team-name "Engineering" --key-name "local-dev-key"
"""
from __future__ import annotations

import argparse
import asyncio
import sys

from app.core.config import get_settings
from app.database.connection import DatabaseManager
from app.schemas.team import ApiKeyCreate, TeamCreate
from app.services.api_key_service import ApiKeyService
from app.services.team_service import TeamService, slugify


async def seed(team_name: str, team_slug: str | None, key_name: str) -> None:
    settings = get_settings()
    db_manager = DatabaseManager(settings)
    slug = team_slug or slugify(team_name)

    try:
        async with db_manager.session_factory() as session:
            team_service = TeamService(session)
            api_key_service = ApiKeyService(session, pepper=settings.api_key_pepper)

            team = await team_service.get_team_by_slug(slug)
            created_team = False
            if team is None:
                team = await team_service.create_team(
                    TeamCreate(name=team_name, slug=slug)
                )
                created_team = True

            api_key_record, raw_key = await api_key_service.create_api_key(
                team.id,
                ApiKeyCreate(name=key_name),
            )

            print("=" * 64)
            print("Tomato AI Platform - Seed Complete")
            print("=" * 64)
            print(f"Team       : {team.name} ({'created' if created_team else 'existing'})")
            print(f"Team ID    : {team.id}")
            print(f"Team Slug  : {team.slug}")
            print(f"Key ID     : {api_key_record.id}")
            print(f"Key Name   : {api_key_record.name}")
            print(f"Key Prefix : {api_key_record.key_prefix}")
            print("-" * 64)
            print(f"RAW API KEY (shown ONCE — store securely):")
            print(f"  {raw_key}")
            print("=" * 64)
    finally:
        await db_manager.close()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Create an initial team and API key for Tomato AI Platform."
    )
    parser.add_argument("--team-name", default="Default Team", help="Display name for the team.")
    parser.add_argument("--team-slug", default=None, help="Optional unique slug for the team.")
    parser.add_argument("--key-name", default="bootstrap-key", help="Label for the generated API key.")
    return parser.parse_args(argv)


def main() -> None:
    args = parse_args()
    try:
        asyncio.run(seed(args.team_name, args.team_slug, args.key_name))
    except Exception as exc:
        print(f"Seed failed: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
