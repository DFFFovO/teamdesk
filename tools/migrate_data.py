"""把停用或运行中的 SQLite 库一致备份到一个新的本地位置。"""
import argparse
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from store import migrate_schema


def copy_database(source, destination, *, migrate=False):
    source = source.resolve(strict=True)
    destination = destination.resolve()
    if not source.is_file() or destination.exists():
        raise ValueError("源必须是数据库文件，目标必须尚未存在")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(prefix="teamdesk-db-", dir=destination.parent, delete=False) as holder:
        staging = Path(holder.name)
    try:
        with closing(sqlite3.connect(source.as_uri()+"?mode=ro", uri=True)) as original, \
                closing(sqlite3.connect(staging, isolation_level=None)) as result:
            original.backup(result)
            result.row_factory = sqlite3.Row
            if migrate:
                result.execute("PRAGMA foreign_keys=ON")
                result.execute("BEGIN IMMEDIATE")
                migrate_schema(result)
                result.commit()
            integrity = result.execute("PRAGMA integrity_check").fetchone()[0]
            if integrity != "ok":
                raise ValueError(f"数据库完整性检查失败 {integrity}")
            counts = {name: result.execute(f"SELECT count(*) FROM {name}").fetchone()[0]
                      for name in ("tasks", "notes")}
            version = result.execute("PRAGMA user_version").fetchone()[0]
        # 原子创建目标，目标若在操作期间被创建则保留其内容。
        os.link(staging, destination)
        return {"schema": version, "counts": counts}
    finally:
        staging.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--migrate", action="store_true")
    args = parser.parse_args()
    try:
        print(copy_database(args.source, args.destination, migrate=args.migrate))
    except (OSError, sqlite3.Error, ValueError) as exc:
        parser.exit(1, f"备份或迁移失败 {exc}\n")
