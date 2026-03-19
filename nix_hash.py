#!/usr/bin/env python3
"""
Compute the SRI hash that fetchFromGitHub expects, without nix tools.

Usage:
    ./nix_hash.py <url>
    ./nix_hash.py https://github.com/OWNER/REPO/archive/REF.tar.gz
"""

import argparse
import base64
import dataclasses
import hashlib
import io
import logging
import stat
import subprocess
import tarfile
import tempfile
from collections.abc import Iterable
from pathlib import Path
from typing import Self

logger = logging.getLogger(__name__)

ANSI_YELLOW = "\033[33m"
ANSI_RESET = "\033[0m"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", help="URL of .tar.gz file")
    parser.add_argument(
        "--strip-components",
        metavar="N",
        type=int,
        default=0,
        help="Same as `tar --strip-components`",
    )
    args = parser.parse_args()

    url = args.url
    if not url.endswith(".tar.gz"):
        parser.error("URL must end with .tar.gz")

    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)

        download_extract(url, dest=root, strip_components=args.strip_components)

        logger.info("Creating Nix Archive file...")
        nar = NixArchive.create(root)

    logger.info("Hashing Nix Archive...")
    sha256 = base64.b64encode(hashlib.sha256(nar.bytes).digest())

    print(f"sha256-{sha256.decode()}")


def download_extract(url: str, *, dest: Path, strip_components: int) -> None:
    logger.info(f"Downloading and extracting {url}...")
    cmd = ["curl", "-fL", url]
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )

    logger.info("Unpacking tar archive...")
    with tarfile.open(fileobj=proc.stdout, mode="r|gz") as tar:
        for member in tar:
            if strip_components > 0:
                parts = Path(member.name).parts[strip_components:]
                if len(parts) == 0:
                    continue
                member.name = str(Path(*parts))
            tar.extract(member, dest)

    code = proc.wait()
    if code > 0:
        raise subprocess.CalledProcessError(code, cmd)


@dataclasses.dataclass(frozen=True)
class NixArchive:
    bytes: bytes

    @classmethod
    def create(cls, root: Path) -> Self:
        bytes = NARSerializer(root).serialize()
        return cls(bytes=bytes)


class NARSerializer:
    """https://nix.dev/manual/nix/2.28/protocols/nix-archive"""

    def __init__(self, root: Path) -> None:
        self._root = root
        self._buf = io.BytesIO()

    def serialize(self) -> bytes:
        self._write_str("nix-archive-1")
        self._write_nar_obj(self._root)
        return self._buf.getvalue()

    def _write_nar_obj(self, p: Path) -> None:
        self._write_str("(")
        self._write_nar_obj_inner(p)
        self._write_str(")")

    def _write_nar_obj_inner(self, p: Path) -> None:
        match p.lstat().st_mode:
            case mode if stat.S_ISREG(mode):
                self._write_str("type")
                self._write_str("regular")
                self._write_regular(
                    contents=p.read_bytes(),
                    is_executable=(mode & stat.S_IXUSR) != 0,
                )
            case mode if stat.S_ISLNK(mode):
                self._write_str("type")
                self._write_str("symlink")
                self._write_symlink(target=p.readlink().as_posix())
            case mode if stat.S_ISDIR(mode):
                self._write_str("type")
                self._write_str("directory")
                self._write_directory(entries=p.iterdir())
            case mode:
                raise ValueError(f"Unsupported file type {mode}: {p}")

    def _write_regular(self, *, contents: bytes, is_executable: bool) -> None:
        if is_executable:
            self._write_str("executable")
            self._write_str("")
        self._write_str("contents")
        self._write_str(contents)

    def _write_symlink(self, *, target: str) -> None:
        self._write_str("target")
        self._write_str(target)

    def _write_directory(self, *, entries: Iterable[Path]) -> None:
        for entry in sorted(entries, key=lambda p: p.name):
            self._write_directory_entry(entry)

    def _write_directory_entry(self, p: Path) -> None:
        self._write_str("entry")
        self._write_str("(")
        self._write_str("name")
        self._write_str(p.name)
        self._write_str("node")
        self._write_nar_obj(p)
        self._write_str(")")

    def _write(self, b: bytes) -> None:
        self._buf.write(b)

    def _write_str(self, s: str | bytes) -> None:
        s_len = len(s)
        padding = (8 - s_len % 8) % 8
        self._write(s_len.to_bytes(8, "little"))
        self._write(s.encode() if isinstance(s, str) else s)
        self._write(b"\x00" * padding)


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format=f"{ANSI_YELLOW}>>> %(msg)s{ANSI_RESET}",
    )
    main()
