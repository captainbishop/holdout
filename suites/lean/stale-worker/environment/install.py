"""Install the Lean release named in lean.lock, keeping only what checking a proof needs."""

import hashlib
import platform
import sys
import tarfile
import tempfile
import urllib.request

import zstandard

SKIP_ENDS = (".a", ".ilean")
SKIP_STARTS = ("bin/", "include/", "share/", "src/", "lib/clang/", "lib/glibc/")

lock, target = sys.argv[1:]
machine = platform.machine()
matches = [line.split() for line in open(lock) if line.split()[0] == machine]
if len(matches) != 1:
    raise SystemExit(f"no Lean release listed for {machine}")
_, digest, url = matches[0]

with tempfile.TemporaryFile() as archive:
    seen = hashlib.sha256()
    with urllib.request.urlopen(url, timeout=600) as response:
        while chunk := response.read(1 << 20):
            seen.update(chunk)
            archive.write(chunk)
    if seen.hexdigest() != digest:
        raise SystemExit(f"checksum mismatch: {url}")
    archive.seek(0)
    stream = zstandard.ZstdDecompressor(max_window_size=1 << 31).stream_reader(archive)
    with tarfile.open(fileobj=stream, mode="r|") as tar:
        for item in tar:
            # Every path starts with a folder named after the release.
            name = item.name.removeprefix("./").partition("/")[2]
            if not name or name.endswith(SKIP_ENDS) or (name.startswith(SKIP_STARTS) and name != "bin/lean"):
                continue
            item.name = name
            if item.islnk():
                item.linkname = item.linkname.removeprefix("./").partition("/")[2]
            tar.extract(item, target, filter="data")
