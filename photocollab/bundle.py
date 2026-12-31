"""Several files in one zip file, which is made while it is sent. So it needs no room on the server, and starts at once."""
import os
import time
import zipfile
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import BinaryIO

PART = 1 << 20


class _Sent:
    """What zipfile writes to. It cannot go back, so zipfile writes everything in order."""

    def __init__(self):
        self.parts: list[bytes] = []

    def write(self, data) -> int:
        self.parts.append(bytes(data))
        return len(data)

    def flush(self) -> None:
        pass

    def take(self) -> bytes:
        data = b"".join(self.parts)
        self.parts.clear()
        return data


def _free(name: str, used: set[str]) -> str:
    """The name, with a number if another file has it. Computers often see capitals and small letters as the same."""
    path, new, number = Path(name), name, 2
    while new.lower() in used:
        new, number = f"{path.stem} ({number}){path.suffix}", number + 1
    used.add(new.lower())
    return new


def zipped(files: Iterable[tuple[str, BinaryIO | None]], note: str) -> Iterator[bytes]:
    """The zip file, in parts. The files are not made smaller, because photos and videos already are. Those that cannot
    be read, which are None, are listed in a text file that starts with `note`."""
    sent, used, missing = _Sent(), set(), []
    with zipfile.ZipFile(sent, "w", zipfile.ZIP_STORED) as bundle:
        for name, file in files:
            if file is None:
                missing.append(name)
                continue
            with file:
                about = os.fstat(file.fileno())
                entry = zipfile.ZipInfo(_free(name, used), max(time.localtime(about.st_mtime)[:6], (1980, 1, 1, 0, 0, 0)))
                entry.file_size, entry.external_attr = about.st_size, 0o644 << 16  # the size tells zipfile how to write very large ones
                with bundle.open(entry, "w") as into:
                    while part := file.read(PART):
                        into.write(part)
                        yield sent.take()
        if missing:
            bundle.writestr(_free("Not included.txt", used), "\r\n".join([note, "", *missing, ""]))
    yield sent.take()
