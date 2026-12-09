import argparse

from miprism_web import catalog, datasets
from miprism_web.db import connect, json_text, query
from miprism_web.settings import Settings


def main():
    parser = argparse.ArgumentParser(description="Manage miprism Web storage")
    command = parser.add_subparsers(dest="command", required=True)
    command.add_parser("seed-catalog")
    command.add_parser("cleanup")
    release = command.add_parser("release")
    release.add_argument("version")
    args = parser.parse_args()
    engine = connect(Settings.from_environment())
    try:
        if args.command == "release":
            print(json_text(datasets.create(engine, args.version)))
        else:
            with engine.begin() as db:
                if args.command == "seed-catalog":
                    catalog.seed(db)
                else:
                    query(db, "DELETE FROM staged WHERE expires_at < now()")
                    query(db, "DELETE FROM sessions WHERE expires_at < now()")
                    query(db, "DELETE FROM oauth_states WHERE expires_at < now()")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
