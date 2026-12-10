import argparse
import json
import sys

from miprism_web import catalog, research, storage_ops
from miprism_web.blob_store import BlobStore
from miprism_web.db import connect, json_text, query
from miprism_web.settings import Settings


def main():
    parser = argparse.ArgumentParser(description="Manage miprism Web storage")
    command = parser.add_subparsers(dest="command", required=True)
    command.add_parser("seed-catalog")
    command.add_parser("cleanup")
    gc = command.add_parser("gc")
    gc.add_argument("--apply", action="store_true")
    command.add_parser("backup-snapshot")
    command.add_parser("backup-files")
    command.add_parser("restore-files")
    release = command.add_parser("release")
    release.add_argument("version")
    args = parser.parse_args()
    settings = Settings.from_environment()
    engine = connect(settings)
    try:
        if args.command in {"release", "gc", "backup-files", "restore-files"}:
            store = BlobStore(settings.storage)
            store.initialize()
        if args.command == "release":
            print(json_text(research.create(engine, store, args.version)))
        elif args.command == "backup-snapshot":
            storage_ops.snapshot(engine)
        elif args.command == "backup-files":
            storage_ops.backup_files(store, json.load(sys.stdin), sys.stdout.buffer)
        elif args.command == "restore-files":
            print(json_text({"restored": storage_ops.restore_files(store, sys.stdin.buffer)}))
        elif args.command == "gc":
            with engine.begin() as db:
                print(json_text({"orphan_files": storage_ops.collect(db, store, apply=args.apply)}))
                if not args.apply:
                    db.rollback()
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
