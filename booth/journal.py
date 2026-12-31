"""Durable record of every kept picture and where it still has to go.

One journal, several destinations: the USB stick and the EventPics gallery are
both "sinks" over the same list. That keeps one guarantee in one place instead
of two queues that drift apart.

Only the list is on the memory card, never a picture. A picture is in the
memory of the box until it is on the stick, and from then on only there. So
whatever still has to go into the gallery goes there from the stick, and waits
for as long as that one is not plugged in.

SQLite rather than a JSON file on purpose - the box gets unplugged at the end
of the night, usually mid-write.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator

log = logging.getLogger(__name__)

#: FAILED is a picture the destination will not take although everything else
#: goes through. The others go past it, and it is tried again on its own.
#: Whatever waits for a network, a key or a stick is PENDING and in its turn.
PENDING, WORKING, DONE, FAILED = "pending", "working", "done", "failed"

#: Seconds until the next attempt: the first wait, doubled each time, and the
#: longest one. A venue without internet is not asked every second for six
#: hours. Nothing is ever given up, only the waits get longer.
WAIT, WAIT_MAX = 5.0, 300.0
ALONE, ALONE_MAX = 300.0, 3600.0

_SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    path      TEXT NOT NULL,           -- where it was before it came onto the stick
    kind      TEXT NOT NULL,           -- result | shot
    session   TEXT,
    taken_at  REAL,                    -- real capture time, kept for gallery order
    created   REAL NOT NULL,
    target    TEXT,                    -- the event it was taken at, see add()
    stick     TEXT,                    -- the stick it is on, and where on it
    place     TEXT
);
CREATE TABLE IF NOT EXISTS sink_state (
    item_id    INTEGER NOT NULL,
    sink       TEXT NOT NULL,
    state      TEXT NOT NULL,
    attempts   INTEGER NOT NULL DEFAULT 0,
    not_before REAL NOT NULL DEFAULT 0, -- backoff after a failure
    last_error TEXT,
    updated    REAL NOT NULL,
    PRIMARY KEY (item_id, sink)
);
CREATE INDEX IF NOT EXISTS idx_sink_pending ON sink_state (sink, state, not_before);
"""


class Journal:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._kept: sqlite3.Connection | None = None
        self._look_lock = threading.RLock()
        self._looking: sqlite3.Connection | None = None
        #: How far the pictures of this evening are, see state_for(): the number
        #: of each by its file name, and its state by number and sink.
        self._numbers: dict[str, int] = {}
        self._states: dict[tuple[int, str], str] = {}
        #: Path, stick and place of each picture of this evening, by its number.
        self._places: dict[int, dict[str, str | None]] = {}
        #: The stick that is plugged in now. Nobody asks for pictures on another.
        self.stick: str | None = None
        #: The same, from a transaction that has not reached the card yet.
        self._changed: dict[tuple[int, str], str] = {}
        with self._open() as db:
            there = {row["name"] for row in db.execute("PRAGMA table_info(items)")}
            for column in ("target", "stick", "place"):
                if column not in there:         # a journal from an earlier version
                    db.execute(f"ALTER TABLE items ADD COLUMN {column} TEXT")

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        """The journal, for one thread at a time. All of it counts, or none.

        One connection for the whole evening. There used to be a new one for
        every look, twice a second, and Python does not close those by itself:
        each left two files and 150 kB behind until the next big clean-up. A
        thousand open files are the limit, and then nothing opens any more.

        One transaction, because the card is waited for at the end of each. A
        kept series used to be a dozen of them, up to four seconds in all.
        """
        with self._lock:
            if self._kept is None:
                self._kept = self._connect()
            db = self._kept
            self._changed = {}
            try:
                db.execute("BEGIN IMMEDIATE")
                yield db
                db.execute("COMMIT")
                self._states.update(self._changed)
            except BaseException as exc:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                if isinstance(exc, sqlite3.Error):
                    # Perhaps only this connection has had enough of the file.
                    db.close()
                    self._kept = None
                raise

    @contextmanager
    def _look(self) -> Iterator[sqlite3.Connection]:
        """The journal, only for reading, on a connection of its own.

        The counts are asked for while a worker is writing. Behind the same
        lock they would wait for the memory card along with the worker. Not for
        the interface thread all the same, see state_for().
        """
        with self._look_lock:
            if self._looking is None:
                self._looking = self._connect()
            try:
                yield self._looking
            except sqlite3.Error:
                self._looking.close()
                self._looking = None
                raise

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None,
                             check_same_thread=False)
        db.row_factory = sqlite3.Row
        # WAL survives a power cut far better than the default journal mode.
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=FULL")
        db.executescript(_SCHEMA)
        return db

    def add(self, path: Path, kind: str, sinks: Iterable[str],
            session: str = "", taken_at: float | None = None, target: str = "") -> int:
        """Remember one picture and everywhere it still has to go."""
        return self.add_all([(path, kind, sinks, taken_at)], session, target)[0]

    def add_all(self, pictures: Iterable[tuple[Path, str, Iterable[str], float | None]],
                session: str = "", target: str = "") -> list[int]:
        """Remember what belongs together: path, kind, sinks, time taken of each.

        `target` is the gallery of the evening. Pictures may wait for days
        until there is a network again, and by then the next event is often
        set up. They still belong to the party they were taken at.
        """
        now, ids, said = time.time(), [], []
        with self._open() as db:
            for path, kind, sinks, taken_at in pictures:
                cur = db.execute(
                    "INSERT INTO items (path, kind, session, taken_at, created, target) "
                    "VALUES (?,?,?,?,?,?)",
                    (str(path), kind, session, taken_at or now, now, target))
                ids.append(int(cur.lastrowid))
                for sink in sinks:
                    db.execute("INSERT OR REPLACE INTO sink_state "
                               "(item_id, sink, state, attempts, not_before, updated) "
                               "VALUES (?,?,?,0,0,?)", (ids[-1], sink, PENDING, now))
                    self._changed[ids[-1], sink] = PENDING
                said.append((Path(path).name, kind, ", ".join(sinks)))
                self._places[ids[-1]] = {"path": str(path), "stick": None, "place": None}
        self._numbers.update((each[0], number) for each, number in zip(said, ids))
        for each in said:
            log.info("Journal: %s (%s) queued for %s", *each)
        return ids

    def placed(self, item_id: int, stick: str, place: str) -> None:
        """This picture is on that stick now, and will be nowhere else."""
        with self._open() as db:
            db.execute("UPDATE items SET stick=?, place=? WHERE id=?", (stick, place, item_id))
        if item_id in self._places:
            self._places[item_id].update(stick=stick, place=place)
            self._numbers[Path(place).name] = item_id

    def known(self, name: str) -> dict[str, Any] | None:
        """Where this one picture of the evening is. From memory, like state_for()."""
        return self._places.get(self._numbers.get(name, 0))

    def owed(self, sink: str) -> set[str]:
        """The paths of all that this sink has not got yet."""
        with self._look() as db:
            return {row["path"] for row in db.execute(
                "SELECT i.path FROM items i JOIN sink_state s ON s.item_id = i.id "
                "WHERE s.sink=? AND s.state!=?", (sink, DONE))}

    def give_up(self, sink: str) -> int:
        """Nothing is owed to this sink any more. Returns how many it did not get."""
        with self._open() as db:
            gone = db.execute("SELECT item_id FROM sink_state WHERE sink=? AND state!=?",
                              (sink, DONE)).fetchall()
            db.execute("UPDATE sink_state SET state=?, updated=? WHERE sink=? AND state!=?",
                       (DONE, time.time(), sink, DONE))
            self._changed.update(((row["item_id"], sink), DONE) for row in gone)
            return len(gone)

    def claim_next(self, sink: str, strict_order: bool = False,
                   after: int = 0) -> dict[str, Any] | None:
        """Oldest item still owed to this sink. Strictly one at a time.

        `strict_order` decides what happens when the oldest item is waiting out
        a failure. Without it the next item is taken instead, which is fine for
        a USB stick - the files land in a folder and nobody looks at the order.
        With it the queue waits: whoever watches the gallery on a big screen
        sees the pictures in the order they arrive, and an evening that comes
        in out of sequence stays that way.

        What lies on a stick that is not plugged in is not asked for. That may
        be the last party, and tonight's pictures do not wait for it.

        `after` asks for the one behind this item, whether its turn has come
        or not. The worker uses it to find out who is at fault.
        """
        now = time.time()
        with self._open() as db:
            row = db.execute(
                "SELECT i.*, s.state, s.attempts, s.not_before FROM items i "
                "JOIN sink_state s ON s.item_id = i.id "
                "WHERE s.sink = ? AND i.id > ? AND (s.state = ? OR s.state = ?) "
                "AND (i.stick IS NULL OR i.stick = ?) "
                # One that failed on its own holds nobody up.
                "AND (s.not_before <= ? OR (? AND s.state = ?)) ORDER BY i.id LIMIT 1",
                (sink, after, PENDING, FAILED, self.stick, now, strict_order,
                 PENDING)).fetchone()
            if row is None or (row["not_before"] > now and not after):
                return None                                  # wait, do not overtake
            db.execute("UPDATE sink_state SET state=?, updated=? WHERE item_id=? AND sink=?",
                       (WORKING, now, row["id"], sink))
            self._changed[row["id"], sink] = WORKING
            return dict(row)

    def done(self, item_id: int, sink: str, sent: bool = True) -> None:
        """Nothing owed any more, because it was `sent` or because it is gone."""
        now = time.time()
        with self._open() as db:
            db.execute("UPDATE sink_state SET state=?, last_error=NULL, updated=? "
                       "WHERE item_id=? AND sink=?", (DONE, now, item_id, sink))
            self._changed[item_id, sink] = DONE
            if sent:
                # One got through, so the way is clear for all that wait for it.
                db.execute("UPDATE sink_state SET attempts=0, not_before=0 "
                           "WHERE sink=? AND state=? AND not_before>0", (sink, PENDING))

    def failed(self, item_id: int, sink: str, error: str, alone: bool = False) -> None:
        """Try again later, and later still the more often it went wrong.

        `alone` says that the trouble is with this one item. It then steps
        aside, and the others go past it.
        """
        now = time.time()
        with self._open() as db:
            row = db.execute("SELECT state, attempts FROM sink_state WHERE item_id=? AND sink=?",
                             (item_id, sink)).fetchone()
            attempts = (row["attempts"] if row else 0) + 1
            first, longest = (ALONE, ALONE_MAX) if alone else (WAIT, WAIT_MAX)
            delay = min(longest, first * (2 ** min(attempts - 1, 10)))
            db.execute("UPDATE sink_state SET state=?, attempts=?, not_before=?, "
                       "last_error=?, updated=? WHERE item_id=? AND sink=?",
                       (FAILED if alone else PENDING, attempts, now + delay, error[:500], now,
                        item_id, sink))
            self._changed[item_id, sink] = FAILED if alone else PENDING
        log.warning("Journal: %s attempt %s for item %s failed (%s), retry in %.0fs",
                    sink, attempts, item_id, error, delay)

    def step_aside(self, item_id: int, sink: str) -> None:
        """Another one went through right after this one failed: its own fault."""
        with self._open() as db:
            db.execute("UPDATE sink_state SET state=?, attempts=1, not_before=? "
                       "WHERE item_id=? AND sink=?",
                       (FAILED, time.time() + ALONE, item_id, sink))
            self._changed[item_id, sink] = FAILED
        log.warning("Journal: %s goes on without item %s for now", sink, item_id)

    def wake(self, sink: str) -> int:
        """No more waiting: the network is back, or the access has changed."""
        with self._open() as db:
            return db.execute("UPDATE sink_state SET attempts=0, not_before=0 "
                              "WHERE sink=? AND state IN (?, ?) AND not_before>0",
                              (sink, PENDING, FAILED)).rowcount

    def stats(self, sink: str) -> dict[str, Any]:
        """How far this sink is with the pictures on the stick that is plugged in."""
        these = ("FROM sink_state s JOIN items i ON i.id = s.item_id "
                 "WHERE s.sink=? AND (i.stick IS NULL OR i.stick=?) ")
        with self._look() as db:
            rows = db.execute(f"SELECT s.state, COUNT(*) n {these} GROUP BY s.state",
                              (sink, self.stick)).fetchall()
            counts = {r["state"]: r["n"] for r in rows}
            last = db.execute(f"SELECT s.updated {these} AND s.state=? "
                              "ORDER BY s.updated DESC LIMIT 1",
                              (sink, self.stick, DONE)).fetchone()
            error = {
                state: row["last_error"] for state in (FAILED, PENDING)
                for row in db.execute(
                    f"SELECT s.last_error {these} AND s.state=? AND s.attempts>0 "
                    "AND s.last_error IS NOT NULL ORDER BY i.id LIMIT 1",
                    (sink, self.stick, state))}
        return {
            "sink": sink,
            "done": counts.get(DONE, 0),
            "pending": counts.get(PENDING, 0) + counts.get(WORKING, 0),
            "failed": counts.get(FAILED, 0),
            "last_done_at": last["updated"] if last else None,
            #: Why some were not taken, and what the others are waiting for.
            "last_error": error.get(FAILED),
            "waiting_for": error.get(PENDING),
        }

    def elsewhere(self, sink: str, event: str) -> int:
        """How many of this event are on a stick that is not plugged in."""
        with self._look() as db:
            return db.execute(
                "SELECT COUNT(*) FROM sink_state s JOIN items i ON i.id = s.item_id "
                "WHERE s.sink=? AND s.state!=? AND i.target LIKE ? AND i.stick IS NOT NULL "
                "AND i.stick IS NOT ?", (sink, DONE, f"{event}/%", self.stick)).fetchone()[0]

    def state_for(self, name: str, sink: str) -> str | None:
        """What this one picture of the evening is doing at this one sink.

        The result screen waits for the gallery link, and until now it waited
        silently: guests saw an empty space where the QR code would appear,
        with nothing saying that anything was happening at all.

        From memory, because the screen asks ten times a second. In the file,
        SQLite writes down every reader as well, and that note stands in line
        behind whatever the card is busy with. The screen stood still for more
        than a second over it.
        """
        return self._states.get((self._numbers.get(name, 0), sink))

    def start_over(self) -> None:
        """After a restart nothing is in flight, and everything gets a new chance."""
        with self._open() as db:
            db.execute("UPDATE sink_state SET state=?, attempts=0, not_before=0 WHERE state!=?",
                       (PENDING, DONE))
