"""Reserve public TCP ports while the caller holds a SQLite write transaction."""
import time
from itertools import chain

from flask import current_app

from .domain import FormError
from .range import RangeError, published_tcp_ports


FIRST_PORT = 8400
PORT_LIMIT = 10000  # exclusive


def available_environment_ports(db, *, exclude=()):
    """Yield and reserve each free port once, even for a batch of AWDP starts."""
    cursor = db.execute("SELECT value FROM app_meta WHERE key = 'env_port_cursor'").fetchone()
    if cursor is None:
        # Before the circular allocator, the largest historical port was the last one issued.
        highest = db.execute("SELECT MAX(port) FROM env_ports").fetchone()[0]
        start = current_app.config["ENV_PORT_START"]
        if highest is not None:
            start = max(start, highest + 1)
    else:
        start = int(cursor[0]) + 1
    if not FIRST_PORT <= start < PORT_LIMIT:
        start = FIRST_PORT

    occupied = {row[0] for row in db.execute(
        """SELECT host_port FROM breach_environments WHERE status IN ('starting','running')
           AND host_port >= ? AND host_port < ?""", (FIRST_PORT, PORT_LIMIT),
    )}
    try:
        occupied.update(published_tcp_ports())
    except RangeError as error:
        raise FormError(str(error)) from error
    occupied.update(exclude)
    for port in chain(range(start, PORT_LIMIT), range(FIRST_PORT, start)):
        if port in occupied:
            continue
        # Old versions kept the unique host_port on stopped and failed rows.
        db.execute(
            "UPDATE breach_environments SET host_port = NULL WHERE host_port = ? AND status IN ('stopped','error')",
            (port,),
        )
        db.execute(
            """INSERT INTO env_ports (port, allocated_at) VALUES (?, ?)
               ON CONFLICT(port) DO UPDATE SET allocated_at = excluded.allocated_at""", (port, int(time.time())),
        )
        db.execute(
            """INSERT INTO app_meta (key, value) VALUES ('env_port_cursor', ?)
               ON CONFLICT(key) DO UPDATE SET value = excluded.value""", (str(port),),
        )
        yield port


def allocate_environment_port(db, *, exclude=()):
    port = next(available_environment_ports(db, exclude=exclude), None)
    if port is None:
        raise FormError("8400–9999 范围内的赛题端口已全部占用，请稍后重试。")
    return port
