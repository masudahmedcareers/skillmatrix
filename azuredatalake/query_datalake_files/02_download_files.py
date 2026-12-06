"""
02_download_files.py - download the files into ./files_cache (settings are in 01_test_connection.py).

- Files already there with the same size are NOT downloaded again, so it is safe to run repeatedly.
- Only READS from Azure. The only local deletion is leftover half-finished ".part" files.
- When every file is present it writes a small manifest so 03_run_query.py can check the set is complete.
"""
import json
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from importlib import import_module
from pathlib import Path

try:
    S = import_module("01_test_connection")          # holds the settings and shared helpers
except ModuleNotFoundError:
    sys.exit("01_test_connection.py must be in this folder: it holds the settings.")


def main():
    cache = S.cache_dir()
    cont = S.container()
    with S.step("List the files in Azure"):
        blobs = S.list_files(cont)
        print(f"  {len(blobs)} {S.EXT} files, {sum(b.size for b in blobs) / 1e9:.2f} GB")

    def local(b):
        return cache / Path(b.name).name

    def present(b):
        return local(b).exists() and local(b).stat().st_size == b.size

    for leftover in cache.glob("*.part"):             # from an interrupted earlier download
        leftover.unlink()
    todo = [b for b in blobs if not present(b)]
    need = sum(b.size for b in todo)
    free = shutil.disk_usage(cache).free
    print(f"\nAlready downloaded (skipped): {len(blobs) - len(todo)} files")
    print(f"To download now             : {len(todo)} files, {need / 1e9:.2f} GB (free disk {free / 1e9:.1f} GB)")
    if need + S.MIN_FREE_GB * 1e9 > free:
        sys.exit(f"Not enough free disk space (need {need / 1e9:.1f} GB + {S.MIN_FREE_GB} GB spare).")

    if todo:
        def get(b):
            dest = local(b)
            tmp = dest.with_name(dest.name + ".part")
            with open(tmp, "wb") as f:
                cont.download_blob(b.name).readinto(f)
            tmp.replace(dest)                          # a file only gets its real name when complete
            return b.size

        with S.step(f"Download {len(todo)} files"):
            t0, got = time.perf_counter(), 0
            with ThreadPoolExecutor(S.DOWNLOAD_THREADS) as pool:
                for i, size in enumerate(pool.map(get, todo), 1):
                    got += size
                    if i % 5 == 0 or i == len(todo):
                        rate = got / (time.perf_counter() - t0)
                        print(f"  {i}/{len(todo)} files, {got / 1e9:.2f}/{need / 1e9:.2f} GB, "
                              f"{rate / 1e6:.0f} MB/s, about {S.fmt((need - got) / rate)} left")

    missing = [b for b in blobs if not present(b)]
    if missing:
        sys.exit(f"INCOMPLETE: {len(missing)} files are missing or have the wrong size. Run this script again.")
    S.MANIFEST.write_text(json.dumps({Path(b.name).name: b.size for b in blobs}), encoding="utf-8")
    print(f"\nOK: all {len(blobs)} files are in {cache}. Next: python 03_run_query.py")


if __name__ == "__main__":
    S.run(main)