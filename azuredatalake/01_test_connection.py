"""
01_test_connection.py   (part 1 of 3)
Checks that everything needed is in place. Downloads NOTHING (reads 1 KB of one file).
Safe to run any time.

  Python packages -> Azure CLI login -> list files in the folder -> read test -> disk/cache

Next: 02_download_files.py
"""
import importlib.metadata as md
import shutil
import subprocess
import sys

import time
from contextlib import contextmanager
from pathlib import Path

# ----------------------------------------------------------------------------
# Settings  (ACCOUNT / CONTAINER / PREFIX / CACHE_DIR must be the same in all 3 scripts)
# ----------------------------------------------------------------------------
ACCOUNT = "nelalytcsprodstor01"
CONTAINER = "datalake"
PREFIX = "NWL/cleansed/Unified_SUS_OP/appointment/"

SAFETY_MARGIN_GB = 5             # warn if less than this would be left free after downloading

BASE_DIR = Path(__file__).resolve().parent
CACHE_DIR = BASE_DIR / "orc_cache"
SQL_FILE_CANDIDATES = ["sql_script.txt", "sql_script.sql"]   # 03_run_query.py uses whichever exists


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

timings = Timings()


def check_packages():
    needed = [("duckdb", "duckdb"), ("tzdata", "tzdata"),
              ("azure-identity", "azure.identity"), ("azure-storage-blob", "azure.storage.blob")]
    missing = []
    for dist, module in needed:
        try:
            __import__(module)
            try:
                version = md.version(dist)
            except Exception:
                version = "?"
            print(f"  OK       {dist} {version}")
        except ImportError:
            print(f"  MISSING  {dist}")
            missing.append(dist)
    if missing:
        sys.exit(f"Install the missing packages:  pip install {' '.join(missing)}")
    found = [n for n in SQL_FILE_CANDIDATES if (BASE_DIR / n).exists()]
    if found:
        print(f"  OK       SQL file found: {', '.join(found)}")
    else:
        print(f"  MISSING  SQL file (needed by 03_run_query.py): put {' or '.join(SQL_FILE_CANDIDATES)} "
              f"in {BASE_DIR}")


def check_login():
    az = shutil.which("az")
    if not az:
        sys.exit("Azure CLI ('az') not found on PATH. Install it and run 'az login'.")
    r = subprocess.run(
        [az, "account", "get-access-token", "--resource", "https://storage.azure.com/",
         "--query", "expiresOn", "-o", "tsv"],
        capture_output=True, text=True, timeout=60,
    )
    if r.returncode != 0:
        sys.exit(f"Could not get a storage token. Run 'az login'.\n{r.stderr.strip()}")
    print(f"  OK - storage token available (expires {r.stdout.strip()})")


def main():
    section("PART 1 of 3: test the datalake connection (downloads nothing)")

    with timings.step("Python packages"):
        check_packages()

    with timings.step("Azure CLI login"):
        check_login()

    with timings.step("List files in the datalake folder"):
        cont = container_client()
        blobs = list_orc_blobs(cont)
        sizes = [b.size for b in blobs]
        print(f"  Folder : {CONTAINER}/{PREFIX}")
        print(f"  Files  : {len(blobs)} .orc files, {gb(sum(sizes))} total "
              f"(smallest {min(sizes) / 1e6:.0f} MB, largest {max(sizes) / 1e6:.0f} MB)")
        dates = [b.last_modified for b in blobs if getattr(b, "last_modified", None)]
        if dates:
            print(f"  Files were last modified between {min(dates):%Y-%m-%d} and {max(dates):%Y-%m-%d}")
        for b in blobs[:3]:
            print(f"    {b.name.rsplit('/', 1)[-1]}  ({b.size / 1e6:.0f} MB)")
        if len(blobs) > 3:
            print(f"    ... last: {blobs[-1].name.rsplit('/', 1)[-1]}")

    with timings.step("Everything inside the folder (all file types, sub-folders)"):
        try:
            counts = {}
            for b in cont.list_blobs(name_starts_with=PREFIX):
                ext = Path(b.name).suffix.lower() or "(no extension)"
                n, size = counts.get(ext, (0, 0))
                counts[ext] = (n + 1, size + b.size)
            for ext, (n, size) in sorted(counts.items(), key=lambda kv: -kv[1][1]):
                note = "" if ext == ".orc" else "   <-- NOT downloaded by 02_download_files.py"
                print(f"    {ext:<16} {n:>6} files  {gb(size)}{note}")
            subs = [i.name for i in cont.walk_blobs(name_starts_with=PREFIX, delimiter="/")
                    if i.name.endswith("/")]
            if subs:
                print(f"  Sub-folders inside {PREFIX}: " + ", ".join(x[len(PREFIX):] for x in subs[:20]))
            else:
                print("  No sub-folders - all files are directly in this folder.")
        except Exception as e:
            print(f"  Could not list the folder contents ({e}). Not needed for the other steps.")

    with timings.step("Neighbouring folders (is newer data somewhere else?)"):
        try:
            parent = PREFIX.rstrip("/").rsplit("/", 1)[0] + "/"
            folders = [i.name for i in cont.walk_blobs(name_starts_with=parent, delimiter="/")
                       if i.name.endswith("/")]
            print(f"  Folders inside {parent}  ({len(folders)} found):")
            for f in folders[:60]:
                mark = "   <-- the folder these scripts download" if f == PREFIX else ""
                print(f"    {f[len(parent):]}{mark}")
            if len(folders) > 60:
                print(f"    ... and {len(folders) - 60} more")
        except Exception as e:
            print(f"  Could not list neighbouring folders ({e}). Not needed for the other steps.")

    with timings.step("Read test (first 1 KB of one file)"):
        data = cont.get_blob_client(blobs[0].name).download_blob(offset=0, length=1024).readall()
        if data[:3] == b"ORC":
            print("  OK - file can be read and is a valid ORC file")
        else:
            sys.exit(f"File was readable but does not start with the ORC marker: {data[:8]!r}")

    with timings.step("Local disk and cache"):
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        cached, todo = cache_status(blobs)
        need = sum(b.size for b in todo)
        free = shutil.disk_usage(CACHE_DIR).free
        print(f"  Cache folder     : {CACHE_DIR}")
        print(f"  Already local    : {len(cached)} files (will be skipped by 02_download_files.py)")
        print(f"  Still to download: {len(todo)} files, {gb(need)}")
        print(f"  Free disk space  : {free / 1e9:.1f} GB")
        if need + SAFETY_MARGIN_GB * 1e9 > free:
            print(f"  WARNING: not enough space for the download plus a {SAFETY_MARGIN_GB} GB margin.")
        else:
            print("  OK - enough space")

    print("\nAll checks passed. Next: python 02_download_files.py")


if __name__ == "__main__":
    run_script(main, timings)