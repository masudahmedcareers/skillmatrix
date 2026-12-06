"""
01_test_connection.py - ALL SETTINGS live here, plus a connection test.

Edit the SETTINGS block below. 02_download_files.py and 03_run_query.py import this file, so keep it
in the same folder (you do not have to run it first). Run it to check: packages, Azure login, what is
in the folder, a 1 KB read test and free disk space. It only READS from Azure.
"""
import contextlib
import os
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

# ================================== SETTINGS ==================================
ACCOUNT = "nelalytcsprodstor01"                         # Azure storage account
CONTAINER = "datalake"                                  # container name
PREFIX = "NWL/cleansed/Unified_SUS_OP/appointment/"     # folder inside the container (end with /)
FILE_TYPE = "orc"                                       # "orc", "parquet" or "csv"
SQL_FILE = "sql_script.sql"                             # your query (next to the scripts); reads table `files`
OUTPUT_FILE = "aggregated_op_results.csv"               # result file, written next to the scripts
COLUMNS = {                                             # column in the data -> short name used in the SQL
    "appointment.commissioning.service_agreement.provider": "provider",
    "system.interchange.received_date": "received_date",
    "appointment.date": "appointment_date",
}
DOWNLOAD_THREADS = 6                                    # parallel downloads
MIN_FREE_GB = 5                                         # keep at least this much disk free when downloading
# ==============================================================================

BASE_DIR = Path(__file__).resolve().parent
CACHE_DIR = BASE_DIR / "files_cache"
EXT = "." + FILE_TYPE
MANIFEST = CACHE_DIR / f"_manifest_{FILE_TYPE}.json"   # written by 02 when the download is complete
READERS = {"orc": "read_orc('{}')", "parquet": "read_parquet('{}')", "csv": "read_csv('{}', header = true)"}
if FILE_TYPE not in READERS:
    sys.exit(f'FILE_TYPE must be one of {list(READERS)}, not "{FILE_TYPE}" (see SETTINGS in 01_test_connection.py).')

try:  # Windows: the ORC reader needs a time-zone database (pip install tzdata)
    import tzdata
    os.environ["TZDIR"] = os.path.join(os.path.dirname(tzdata.__file__), "zoneinfo")
except ImportError:
    pass


# ================================== HELPERS ===================================
def fmt(sec):
    if sec < 60:
        return f"{sec:.1f}s"
    m, s = divmod(int(sec), 60)
    h, m = divmod(m, 60)
    return f"{h}h{m:02d}m{s:02d}s" if h else f"{m}m{s:02d}s"


@contextlib.contextmanager
def step(label):
    """Print a heading, then how long the step took (also when it fails)."""
    print(f"\n>> {label}")
    t = time.perf_counter()
    try:
        yield
    finally:
        print(f"   took {fmt(time.perf_counter() - t)}")


def run(main):
    """Run a script's main(); show errors as one clear line instead of a traceback."""
    try:
        main()
    except (SystemExit, KeyboardInterrupt):
        raise
    except Exception as e:
        sys.exit(f"FAILED: {type(e).__name__}: {e}")


def credential():
    """Your `az login` session. `az` can be slow to start on Windows, so allow it up to 60 s (default is 10)."""
    from azure.identity import AzureCliCredential
    return AzureCliCredential(process_timeout=60)


def container():
    """Azure container client using your `az login` session (read-only use in these scripts)."""
    from azure.storage.blob import BlobServiceClient
    svc = BlobServiceClient(f"https://{ACCOUNT}.blob.core.windows.net", credential=credential())
    return svc.get_container_client(CONTAINER)


def pick_files(blobs):
    """Only the files of FILE_TYPE. Stops if there are none, or if two share a name (they would overwrite)."""
    picked = sorted((b for b in blobs if b.name.lower().endswith(EXT)), key=lambda b: b.name)
    if not picked:
        sys.exit(f"No {EXT} files under {CONTAINER}/{PREFIX}. Run 01_test_connection.py to see what is there.")
    names = [Path(b.name).name for b in picked]
    if len(set(names)) != len(names):
        sys.exit("Two files in different sub-folders have the same name; they would overwrite each other locally.")
    return picked


def list_files(cont):
    return pick_files(cont.list_blobs(name_starts_with=PREFIX))


def cache_dir():
    """The local download folder. Stops with the fix if the old 'orc_cache' folder is still around."""
    if (BASE_DIR / "orc_cache").exists() and not CACHE_DIR.exists():
        sys.exit(f"Found the old folder 'orc_cache'. Rename it once, then run again (PowerShell, in {BASE_DIR}):\n"
                 f"    Rename-Item orc_cache files_cache")
    CACHE_DIR.mkdir(exist_ok=True)
    return CACHE_DIR


# ============================== THE CONNECTION TEST ===========================
def main():
    sql = BASE_DIR / SQL_FILE
    print(f"Settings : {FILE_TYPE} files in {CONTAINER}/{PREFIX} (account {ACCOUNT})")
    print(f"SQL file : {sql}  ({'found' if sql.exists() else 'MISSING'})")
    print(f"Download : {CACHE_DIR}")
    print(f"Result   : {BASE_DIR / OUTPUT_FILE}")

    with step("Python packages"):
        for module, pip_name in [("azure.identity", "azure-identity"), ("azure.storage.blob", "azure-storage-blob"),
                                 ("duckdb", "duckdb"), ("tzdata", "tzdata")]:
            try:
                __import__(module)
                print(f"  OK       {pip_name}")
            except ImportError:
                print(f"  MISSING  {pip_name}  ->  pip install {pip_name}")

    with step("Azure login (your 'az login' session)"):
        token = credential().get_token("https://storage.azure.com/.default")
        print(f"  OK - signed in, token valid until {datetime.fromtimestamp(token.expires_on):%Y-%m-%d %H:%M}")

    cont = container()
    with step("List the folder (all file types)"):
        everything = []
        for b in cont.list_blobs(name_starts_with=PREFIX):
            everything.append(b)
            if len(everything) % 1000 == 0:
                print(f"  ... {len(everything):,} files listed so far")
        kinds = {}
        for b in everything:
            ext = Path(b.name).suffix.lower() or "(none)"
            n, size = kinds.get(ext, (0, 0))
            kinds[ext] = (n + 1, size + b.size)
        for ext, (n, size) in sorted(kinds.items(), key=lambda kv: -kv[1][1]):
            print(f"  {ext:<10}{n:>6} files{size / 1e9:>9.2f} GB" + ("   <-- FILE_TYPE" if ext == EXT else ""))
        supported = [e[1:] for e in kinds if e[1:] in READERS]
        if EXT not in kinds:
            sys.exit(f'No {EXT} files here. ' + (f'Set FILE_TYPE = "{supported[0]}" in SETTINGS.' if supported
                                                 else "None of orc / parquet / csv found - check PREFIX."))
        if len(supported) > 1:
            print(f"  NOTE: other supported types are present too; only {EXT} is used.")
        blobs = pick_files(everything)
        dates = [b.last_modified for b in blobs if getattr(b, "last_modified", None)]
        if dates:
            print(f"  {len(blobs)} {EXT} files, last modified {min(dates):%Y-%m-%d} to {max(dates):%Y-%m-%d}")

    with step("Read test (first 1 KB of one file)"):
        data = cont.get_blob_client(blobs[0].name).download_blob(offset=0, length=1024).readall()
        magic = {"orc": b"ORC", "parquet": b"PAR1"}.get(FILE_TYPE)
        if magic is None:                                   # csv: show what the file looks like
            print("  First lines (check the columns and date format):")
            for line in data.decode("utf-8", "replace").splitlines()[:3]:
                print("   ", line[:200])
        elif data.startswith(magic):
            print(f"  OK - a valid {FILE_TYPE} file")
        else:
            sys.exit(f"The file does not start with the {FILE_TYPE} marker {magic!r}; FILE_TYPE is probably wrong.")

    with step("Disk space"):
        def local(b):
            return CACHE_DIR / Path(b.name).name
        todo = [b for b in blobs if not (local(b).exists() and local(b).stat().st_size == b.size)]
        need = sum(b.size for b in todo)
        free = shutil.disk_usage(BASE_DIR).free
        print(f"  Already downloaded: {len(blobs) - len(todo)} files; still to download: {len(todo)} files, {need / 1e9:.2f} GB")
        print(f"  Free disk space   : {free / 1e9:.1f} GB" +
              ("   <-- NOT ENOUGH" if need + MIN_FREE_GB * 1e9 > free else "   (enough)"))
    print("\nAll checks done. Next: python 02_download_files.py")


if __name__ == "__main__":
    run(main)