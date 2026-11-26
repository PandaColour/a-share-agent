"""Process-local reservations shared by desktop single and batch controllers."""
from pathlib import Path
from threading import Lock

_lock = Lock()
_owners = {}


def reserve(root, symbols, owner):
    directory = str(Path(root).resolve())
    keys = {(directory, symbol) for symbol in symbols}
    with _lock:
        active = {symbol for path, symbol in _owners if path == directory}
        requested = set(symbols)
        busy = sorted(active if '*' in requested else
                      requested if '*' in active else requested & active)
        if busy:
            return busy
        _owners.update({key: owner for key in keys})
    return []


def release(owner):
    with _lock:
        for key in [key for key, value in _owners.items() if value is owner]:
            del _owners[key]
