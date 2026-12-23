from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

import pytest

from nest.storage.db import Database, SchemaTooNew, load_migrations


async def test_fresh_database_is_migrated_with_wal(tmp_path: Path) -> None:
    db = await Database.open(tmp_path / "data" / "nest.db")
    try:
        assert await db.schema_version() == len(load_migrations())
        assert (await db.fetchone("PRAGMA journal_mode"))[0] == "wal"
        assert await db.fetchone("SELECT name FROM sqlite_master WHERE name='settings'") is not None
    finally:
        await db.close()


async def test_reopen_is_idempotent(tmp_path: Path) -> None:
    path = tmp_path / "nest.db"
    for _ in range(2):
        db = await Database.open(path)
        version = await db.schema_version()
        await db.close()
    assert version == len(load_migrations())


async def test_transaction_commits_and_rolls_back(tmp_path: Path) -> None:
    db = await Database.open(tmp_path / "nest.db")
    try:
        async with db.transaction() as conn:
            await conn.execute("INSERT INTO settings VALUES ('a', '1', 0)")
        with pytest.raises(RuntimeError):
            async with db.transaction() as conn:
                await conn.execute("INSERT INTO settings VALUES ('b', '2', 0)")
                raise RuntimeError("boom")
        rows = await db.fetchall("SELECT key FROM settings ORDER BY key")
        assert [row["key"] for row in rows] == ["a"]
    finally:
        await db.close()


async def test_refuses_database_from_newer_version(tmp_path: Path) -> None:
    path = tmp_path / "nest.db"
    with sqlite3.connect(path) as raw:
        raw.execute("PRAGMA user_version = 999")
    with pytest.raises(SchemaTooNew):
        await Database.open(path)


def test_migration_numbers_are_contiguous() -> None:
    numbers = [number for number, _, _ in load_migrations()]
    assert numbers == list(range(1, len(numbers) + 1))


async def test_cancelled_begin_cannot_leave_a_transaction_open(tmp_path: Path) -> None:
    path = tmp_path / "nest.db"
    db = await Database.open(path)
    blocker = sqlite3.connect(path, isolation_level=None)
    started = asyncio.Event()

    async def write() -> None:
        started.set()
        async with db.transaction() as conn:
            await conn.execute("INSERT INTO settings VALUES ('next', 'ok', 0)")

    try:
        blocker.execute("BEGIN IMMEDIATE")
        task = asyncio.create_task(write())
        await started.wait()  # BEGIN is queued on the worker; its caller is suspended
        task.cancel()
        blocker.rollback()
        with pytest.raises(asyncio.CancelledError):
            await task
        await write()
        assert (await db.fetchone("SELECT value FROM settings WHERE key='next'"))[0] == "ok"
    finally:
        blocker.close()
        await db.close()


async def test_only_writer_can_read_uncommitted_rows(tmp_path: Path) -> None:
    db = await Database.open(tmp_path / "nest.db")
    sql = "SELECT value FROM settings WHERE key='draft'"
    try:
        with pytest.raises(ValueError, match="abort"):
            async with db.transaction() as conn:
                await conn.execute("INSERT INTO settings VALUES ('draft', 'x', 0)")
                async with asyncio.timeout(2):
                    assert (await db.fetchone(sql))[0] == "x"
                one = asyncio.create_task(db.fetchone(sql))
                many = asyncio.create_task(db.fetchall(sql))
                await asyncio.wait({one, many}, timeout=0.1)
                raise ValueError("abort")
        assert await asyncio.wait_for(one, 2) is None
        assert await asyncio.wait_for(many, 2) == []
    finally:
        await db.close()


async def test_failed_commit_rolls_back_deferred_constraint(tmp_path: Path) -> None:
    db = await Database.open(tmp_path / "nest.db")
    try:
        async with db.transaction() as conn:
            await conn.execute("CREATE TABLE parent (id INTEGER PRIMARY KEY)")
            await conn.execute("CREATE TABLE child (id REFERENCES parent(id) DEFERRABLE INITIALLY DEFERRED)")
        with pytest.raises(sqlite3.IntegrityError):
            async with db.transaction() as conn:
                await conn.execute("INSERT INTO child VALUES (1)")
        async with db.transaction() as conn:
            await conn.execute("INSERT INTO parent VALUES (1)")
        assert not await db.fetchall("SELECT * FROM child")
    finally:
        await db.close()


async def test_cancellation_during_rollback_does_not_unlock_early(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = await Database.open(tmp_path / "nest.db")
    wrote, cleaning, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    rollback = db._conn.rollback

    async def slow_rollback() -> None:
        cleaning.set()
        await release.wait()
        await rollback()

    async def writer() -> None:
        async with db.transaction() as conn:
            await conn.execute("INSERT INTO settings VALUES ('draft', 'x', 0)")
            wrote.set()
            await asyncio.Event().wait()

    monkeypatch.setattr(db._conn, "rollback", slow_rollback)
    task = asyncio.create_task(writer())
    try:
        await asyncio.wait_for(wrote.wait(), 2)
        task.cancel()
        await asyncio.wait_for(cleaning.wait(), 2)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 2)
        assert not await db.fetchall("SELECT * FROM settings WHERE key='draft'")
    finally:
        release.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await db.close()


async def test_nested_write_fails_without_rolling_back_outer_write(tmp_path: Path) -> None:
    db = await Database.open(tmp_path / "nest.db")
    try:
        async with asyncio.timeout(3), db.transaction() as conn:
            await conn.execute("INSERT INTO settings VALUES ('outer', '1', 0)")
            with pytest.raises(RuntimeError, match="嵌套"):
                async with db.transaction():
                    pytest.fail("unexpected nested transaction")
            assert len(await db.fetchall("SELECT * FROM settings WHERE key='outer'")) == 1
        assert await db.fetchone("SELECT * FROM settings WHERE key='outer'")
    finally:
        await db.close()


async def test_rollback_failure_retires_connection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db = await Database.open(tmp_path / "nest.db")

    async def broken() -> None:
        raise sqlite3.OperationalError("rollback failed")

    monkeypatch.setattr(db._conn, "rollback", broken)
    try:
        with pytest.raises(sqlite3.OperationalError, match="rollback failed"):
            async with db.transaction() as conn:
                await conn.execute("INSERT INTO settings VALUES ('draft', 'x', 0)")
                raise RuntimeError("abort")
        with pytest.raises(ValueError, match=r"no active connection|closed"):
            await db.fetchone("SELECT 1")
    finally:
        await db.close()


async def test_upgrade_preserves_topic_keys_and_missing_legacy_anchors(tmp_path: Path) -> None:
    path = tmp_path / "v51.db"
    with sqlite3.connect(path) as raw:
        for _, _, sql in load_migrations()[:51]:
            raw.executescript(sql)
        raw.execute("PRAGMA user_version=51")
        raw.execute("""INSERT INTO accounts(id, platform, self_id, http_url, ws_url, created_at, updated_at)
                     VALUES ('qq:1', 'qq', '1', '', '', 0, 0)""")
        raw.execute("""INSERT INTO channels(id, account_id, kind, external_id, topic_from)
                     VALUES (1,'qq:1','private','7',1), (2,'qq:1','private','8',1)""")
        raw.execute("""INSERT INTO messages(id, channel_id, external_id, sender_id, sender_name,
                     from_self, text, segments, sent_at, received_at, source)
                     VALUES (1,1,'a','7','Demo',0,'hello','[]',150,300,'live')""")
    raw.close()
    db = await Database.open(path)
    try:
        rows = await db.fetchall("SELECT topic_from, topic_at FROM channels ORDER BY id")
        assert [tuple(row) for row in rows] == [(1, 150), (1, None)]
    finally:
        await db.close()
