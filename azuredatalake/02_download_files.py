"""
02_download_files.py   (part 2 of 3)
Downloads the ORC files from the Azure datalake into ./orc_cache.

  - A file already in ./orc_cache with the same size is NOT downloaded again, so you can
    re-run this safely (it only fetches what is missing or changed).
  - Azure is READ-ONLY here (list + download). Nothing in the datalake is changed.
  - The only local deletions are leftover half-finished ".part" files.
  - When finished it writes ./orc_cache/_manifest.json so 03_run_query.py can check that
    the local copy is complete.

Next: 03_run_query.py   (can then be re-run as often as you like without downloading)
"""
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import json
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

# ----------------------------------------------------------------------------
# Settings  (ACCOUNT / CONTAINER / PREFIX / CACHE_DIR must be the same in all 3 scripts)
# ----------------------------------------------------------------------------
ACCOUNT = "nelalytcsprodstor01"
CONTAINER = "datalake"
PREFIX = "NWL/cleansed/Unified_SUS_OP/appointment/"

SAFETY_MARGIN_GB = 5             # keep at least this much disk free when downloading

BASE_DIR = Path(__file__).resolve().parent
CACHE_DIR = BASE_DIR / "orc_cache"
MANIFEST_FILE = CACHE_DIR / "_manifest.json"


# ----------------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------------
def fmt_time(seconds):
    if seconds < 60:
        return f"{seconds:.1f}s"
    m, s = divmod(int(round(seconds)), 60)
    h, m = divmod(m, 60)
    return f"{h}h{m:02d}m{s:02d}s" if h else f"{m}m{s:02d}s"


def gb(n_bytes):
    return f"{n_bytes / 1e9:.2f} GB"


def section(title):
    print("\n" + "=" * 70)
    print(title)
    print("=" * 70)


class Timings:
    """Times each step, prints it as it finishes, and prints a table at the end."""

    def __init__(self):
        self.rows = []
        self._t0 = time.perf_counter()

    @contextmanager
    def step(self, label):
        print(f"\n>> {label}")
        t = time.perf_counter()
        try:
            yield
        finally:                     # also runs when the step fails or exits
            dt = time.perf_counter() - t
            self.rows.append((label, dt))
            print(f"   [{label}] took {fmt_time(dt)}")

    def summary(self):
        if not self.rows:
            return
        section("TIME SPENT")
        width = max(len(label) for label, _ in self.rows)
        for label, dt in self.rows:
            print(f"  {label:<{width}}  {fmt_time(dt)}")
        print(f"  {'TOTAL':<{width}}  {fmt_time(time.perf_counter() - self._t0)}")


def explain_error(err):
    """A short hint for the most common failures."""
    msg = str(err)
    if "403" in msg or "AuthorizationPermissionMismatch" in msg:
        return "You need 'Storage Blob Data Reader' on the storage account/container."
    if "AADSTS" in msg or "redential" in msg or "az login" in msg:
        return "Run 'az login' again (and 'az account set --subscription <id>' if needed)."
    if "SSL" in msg or "certificate" in msg.lower():
        return "SSL/certificate problem - check proxy/VPN settings."
    return None


def run_script(main, timings):
    code = 0
    try:
        main()
    except SystemExit as e:
        if isinstance(e.code, str):          # sys.exit("message")
            print(f"\nSTOPPED: {e.code}")
            code = 1
        else:
            code = e.code or 0
    except Exception as e:
        print(f"\nFAILED: {e}")
        hint = explain_error(e)
        if hint:
            print(f"Hint: {hint}")
        code = 1
    finally:
        timings.summary()
    sys.exit(code)


def container_client():
    from azure.identity import AzureCliCredential
    from azure.storage.blob import BlobServiceClient
    svc = BlobServiceClient(f"https://{ACCOUNT}.blob.core.windows.net", credential=AzureCliCredential())
    return svc.get_container_client(CONTAINER)


def list_orc_blobs(cont):
    blobs = [b for b in cont.list_blobs(name_starts_with=PREFIX) if b.name.lower().endswith(".orc")]
    if not blobs:
        sys.exit(f"No .orc files found under {CONTAINER}/{PREFIX}")
    return blobs


def local_path(blob_name):
    return CACHE_DIR / Path(blob_name).name


def cache_status(blobs):
    """Split blobs into (cached, todo). Cached = already local with exactly the same size."""
    cached, todo = [], []
    for b in blobs:
        p = local_path(b.name)
        if p.exists() and p.stat().st_size == b.size:
            cached.append(b)
        else:
            todo.append(b)
    return cached, todo


def write_manifest(blobs, complete):
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    data = {
        "created": datetime.now().isoformat(timespec="seconds"),
        "complete": complete,
        "files": {Path(b.name).name: b.size for b in blobs},
    }
    MANIFEST_FILE.write_text(json.dumps(data, indent=1), encoding="utf-8")

MAX_FILES = None          # e.g. 3 = download only the first 3 files (quick test); None = all
DOWNLOAD_THREADS = 6

timings = Timings()


def main():
    section("PART 2 of 3: download files into the local cache")

    with timings.step("List files in the datalake"):
        cont = container_client()
        blobs = list_orc_blobs(cont)
        print(f"  {len(blobs)} files, {gb(sum(b.size for b in blobs))} in {CONTAINER}/{PREFIX}")

    selected = blobs[:MAX_FILES] if MAX_FILES else blobs
    if MAX_FILES:
        print(f"  MAX_FILES={MAX_FILES}: only the first {len(selected)} files will be downloaded")

    with timings.step("Check local cache"):
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        for stale in CACHE_DIR.glob("*.part"):          # interrupted earlier download (local only)
            stale.unlink()
        cached, todo = cache_status(selected)
        need = sum(b.size for b in todo)
        free = shutil.disk_usage(CACHE_DIR).free
        print(f"  Cache folder        : {CACHE_DIR}")
        print(f"  Already local       : {len(cached)} files (skipped - not downloaded again)")
        print(f"  To download now     : {len(todo)} files, {gb(need)}")
        print(f"  Free disk space     : {free / 1e9:.1f} GB")

        known = {local_path(b.name).name for b in blobs}
        strays = [p.name for p in CACHE_DIR.glob("*.orc") if p.name not in known]
        if strays:
            print(f"  WARNING: {len(strays)} local .orc file(s) are not in the datalake folder "
                  f"(e.g. {strays[0]}). Delete them by hand if they are not needed; "
                  f"03_run_query.py will refuse to run while they are there.")

        if need + SAFETY_MARGIN_GB * 1e9 > free:
            sys.exit(f"Not enough disk space: need {gb(need)} + {SAFETY_MARGIN_GB} GB margin, "
                     f"have {free / 1e9:.1f} GB free. Free some space or change CACHE_DIR in this script.")

    with timings.step(f"Download {len(todo)} files ({gb(need)})"):
        if not todo:
            print("  Nothing to download - everything is already local.")
        else:
            def fetch(b):
                dest = local_path(b.name)
                tmp = dest.with_suffix(".part")
                with open(tmp, "wb") as fh:
                    cont.download_blob(b.name).readinto(fh)
                tmp.replace(dest)                       # only complete files get the .orc name
                return b.size

            t0 = time.perf_counter()
            done = got = 0
            with ThreadPoolExecutor(DOWNLOAD_THREADS) as ex:
                for size in ex.map(fetch, todo):
                    done += 1
                    got += size
                    if done % 5 == 0 or done == len(todo):
                        elapsed = time.perf_counter() - t0
                        rate = got / elapsed
                        eta = (need - got) / rate
                        print(f"  {done}/{len(todo)} files | {gb(got)}/{gb(need)} | "
                              f"{rate / 1e6:.0f} MB/s | elapsed {fmt_time(elapsed)} | ETA {fmt_time(eta)}")

    with timings.step("Verify and write manifest"):
        _, still_todo = cache_status(blobs)
        complete = not still_todo
        write_manifest(blobs, complete)
        if complete:
            print(f"  OK - all {len(blobs)} files are local and match the datalake sizes.")
        else:
            print(f"  Partial cache: {len(blobs) - len(still_todo)} of {len(blobs)} files local.")
            print("  03_run_query.py will stop unless ALLOW_PARTIAL_CACHE = True there.")

    print("\nDone. Next: python 03_run_query.py")


if __name__ == "__main__":
    run_script(main, timings)