"""
03_run_query.py   (part 3 of 3)
Runs the query in your SQL file (sql_script.txt or sql_script.sql, next to this script)
ONCE over the ORC files in ./orc_cache and writes the result to aggregated_op_results.csv
and aggregated_op_results.txt in the same folder as this script.

  - Exactly one query runs on the data: the SQL from your file, unchanged. The script prints
    which file it used and the exact text it ran. ONLY if that returns 0 rows does it run
    one small extra check (clearly labelled) to show why - see RUN_DIAGNOSTICS_IF_EMPTY.
  - The results files are written by Python from the query result, then each is read back to
    confirm that the number of rows in the file equals the number of rows the query returned.
  - Does NOT touch Azure and does NOT download anything, so re-run it as often as you like
    (e.g. after editing sql_script.sql).
  - Every step is timed; a table of the time spent is printed at the end.
  - Needs the files in ./orc_cache (downloaded by 02_download_files.py) and your SQL file.

In the SQL the data is called `files`, with the columns provider, received_date and
appointment_date (see COLUMNS below) plus source_file (the file a row came from).
"""
import csv
import json
import os
import re
import sys
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

# Windows: the ORC reader needs a tz database. Must be set before DuckDB reads any ORC file.
try:
    import tzdata
    os.environ["TZDIR"] = os.path.join(os.path.dirname(tzdata.__file__), "zoneinfo")
except ImportError:
    print("WARNING: tzdata not installed (pip install tzdata). ORC reads may fail on Windows.")

import duckdb

# ----------------------------------------------------------------------------
# Settings  (CACHE_DIR must match 02_download_files.py)
# ----------------------------------------------------------------------------
# Raw ORC column  ->  short name used in sql_script.sql
COLUMNS = {
    "appointment.commissioning.service_agreement.provider": "provider",
    "system.interchange.received_date": "received_date",
    "appointment.date": "appointment_date",
}

BASE_DIR = Path(__file__).resolve().parent
CACHE_DIR = BASE_DIR / "orc_cache"
MANIFEST_FILE = CACHE_DIR / "_manifest.json"
SQL_FILE_CANDIDATES = ["sql_script.txt", "sql_script.sql"]   # looked for next to this script
OUTPUT_FILES = [                  # every file listed here gets the same result; remove one to skip it
    BASE_DIR / "aggregated_op_results.csv",
    BASE_DIR / "aggregated_op_results.txt",
]
OUTPUT_DELIMITER = ","            # delimiter for the .txt file ("," or "\t" for tab); .csv always uses commas

ALLOW_PARTIAL_CACHE = False       # True = run on whatever files are local (e.g. after a MAX_FILES test)
RUN_DIAGNOSTICS_IF_EMPTY = True   # when your SQL returns 0 rows: run ONE small extra check to show why
EXPECTED_MAX_ROWS = 1000          # just a warning if the result is bigger than you expect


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
    if "Binder Error" in msg:
        return ("A column/table name in sql_script.sql was not found. The data is called "
                "`files` with the columns: provider, received_date, appointment_date, source_file.")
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


def find_sql_file():
    found = [BASE_DIR / n for n in SQL_FILE_CANDIDATES if (BASE_DIR / n).exists()]
    if not found:
        sys.exit("SQL file not found. Put it next to this script, named one of: "
                 + ", ".join(SQL_FILE_CANDIDATES) + f"\n(looked in {BASE_DIR})")
    if len(found) > 1:
        found.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        print("NOTE: more than one SQL file exists (" + ", ".join(p.name for p in found) +
              f"). Using the most recently saved one: {found[0].name}")
    return found[0]


def load_query(path):
    raw = path.read_bytes()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):            # saved as UTF-16 (some Notepad versions)
        text = raw.decode("utf-16")
    else:
        try:
            text = raw.decode("utf-8-sig")                 # also handles a UTF-8 BOM
        except UnicodeDecodeError:
            text = raw.decode("cp1252")
    q = text.strip()
    while q.endswith(";"):
        q = q[:-1].rstrip()
    if not q:
        sys.exit(f"{path.name} is empty.")
    return q


def read_manifest():
    if not MANIFEST_FILE.exists():
        return None
    return json.loads(MANIFEST_FILE.read_text(encoding="utf-8"))


def make_view(conn, file_names):
    """
    `files` = the ORC data of ALL the given files as one table, with the short column names
    used in sql_script.sql, plus a `source_file` column (which file each row came from).

    Each file gets its own read_orc(...) joined with UNION ALL, because the ORC extension's
    wildcard ('*.orc') only read the FIRST file when tested.
    """
    select_list = ", ".join(f'"{raw}" AS {new}' for raw, new in COLUMNS.items())
    parts = [
        f"SELECT {select_list}, '{name}' AS source_file FROM read_orc('{(CACHE_DIR / name).as_posix()}')"
        for name in file_names
    ]
    run(conn, "CREATE OR REPLACE VIEW files AS\n" + "\nUNION ALL\n".join(parts))


def check_cache():
    local = {p.name: p.stat().st_size for p in CACHE_DIR.glob("*.orc")}
    if not local:
        sys.exit(f"No .orc files in {CACHE_DIR}. Run 02_download_files.py first.")
    print(f"  Cache folder : {CACHE_DIR}")
    print(f"  Local files  : {len(local)} ({gb(sum(local.values()))})")

    manifest = read_manifest()
    if manifest is None:
        print("  NOTE: no _manifest.json found, so completeness can't be verified. "
              "Running on the files that are here.")
        return sorted(local)

    expected = manifest["files"]
    print(f"  Manifest     : {len(expected)} files expected (from {manifest['created']})")
    bad = [n for n, size in expected.items() if local.get(n) != size]
    strays = [n for n in local if n not in expected]
    if strays:
        sys.exit(f"{len(strays)} local .orc file(s) are not in the manifest (e.g. {strays[0]}). "
                 f"Delete them from {CACHE_DIR} or re-run 02_download_files.py.")
    if bad and not ALLOW_PARTIAL_CACHE:
        sys.exit(f"{len(bad)} of {len(expected)} files are missing or incomplete locally. "
                 "Run 02_download_files.py again, or set ALLOW_PARTIAL_CACHE = True to run on what is here.")
    if bad:
        print(f"  WARNING: running on a PARTIAL cache ({len(local)} of {len(expected)} files) - "
              "results will not be complete.")
    return sorted(local)


timings = Timings()


def run(conn, sql):
    """Execute and fully consume the result (DuckDB 2.x errors on half-read results)."""
    return conn.execute(sql).fetchall()


def write_results(path, columns, rows):
    """Write header + rows, then read the file back and check the row count matches."""
    is_csv = path.suffix.lower() == ".csv"
    delimiter = "," if is_csv else OUTPUT_DELIMITER
    encoding = "utf-8-sig" if is_csv else "utf-8"      # BOM on .csv so Excel reads it correctly

    def _write(p):
        with open(p, "w", newline="", encoding=encoding) as fh:
            w = csv.writer(fh, delimiter=delimiter)
            w.writerow(columns)
            w.writerows(rows)

    try:
        _write(path)
    except PermissionError:       # e.g. the old file is open in Excel
        alt = path.with_name(f"{path.stem}_{datetime.now():%Y%m%d_%H%M%S}{path.suffix}")
        print(f"  WARNING: {path.name} is locked (open in Excel?). Writing {alt.name} instead.")
        path = alt
        _write(path)

    with open(path, newline="", encoding=encoding) as fh:
        n_in_file = sum(1 for _ in csv.reader(fh, delimiter=delimiter)) - 1   # minus the header line
    if n_in_file != len(rows):
        raise RuntimeError(f"Results file check failed: query returned {len(rows)} rows but "
                           f"{n_in_file} are in {path}")
    return path, n_in_file


def print_preview(columns, rows, limit=10):
    print("  " + " | ".join(columns))
    for r in rows[:limit]:
        print("  " + " | ".join("" if v is None else str(v) for v in r))
    if len(rows) > limit:
        print(f"  ... {len(rows) - limit} more rows in the results file")


def providers_in_sql(sql):
    """Provider codes written inside IN ('RAS', 'RYJ', ...) lists in the SQL (comments ignored)."""
    text = re.sub(r"--[^\n]*", "", sql)
    codes = []
    for group in re.findall(r"\bIN\s*\(([^)]*)\)", text, re.I):
        codes += re.findall(r"'([^']{1,10})'", group)
    return sorted({c for c in codes if re.fullmatch(r"[A-Za-z0-9]+", c)})


def diagnose_empty(conn, sql, n_files):
    section("WHY 0 ROWS?  (one extra check - this is NOT your query)")
    codes = providers_in_sql(sql)
    if codes:
        in_list = ", ".join(f"'{c}'" for c in codes)
        print(f"Looking in all {n_files} files for the providers named in your SQL: {', '.join(codes)}")
        extra = f"""
            SELECT LEFT(provider, 3) AS provider,
                   COUNT(*) AS rows_in_files,
                   MIN(appointment_date)::DATE AS earliest_appointment,
                   MAX(appointment_date)::DATE AS latest_appointment,
                   MAX(received_date)::DATE AS latest_received
            FROM files
            WHERE LEFT(provider, 3) IN ({in_list})
            GROUP BY ALL
            ORDER BY 1
        """
    else:
        print(f"Your SQL has no provider list, so showing the overall appointment dates in all {n_files} files.")
        extra = """
            SELECT COUNT(*) AS rows_in_files,
                   MIN(appointment_date)::DATE AS earliest_appointment,
                   MAX(appointment_date)::DATE AS latest_appointment,
                   MAX(received_date)::DATE AS latest_received
            FROM files
        """
    with timings.step("Extra check: what do the files contain for these providers?"):
        cur = conn.execute(extra)
        columns = [d[0] for d in cur.description]
        rows = cur.fetchall()
    print()
    print_preview(columns, rows, limit=20)
    found = {r[0] for r in rows}
    missing = [c for c in codes if c not in found]
    if missing:
        print(f"\nNo rows at all for: {', '.join(missing)}  -> check the provider code.")

    if codes:
        monthly = f"""
            SELECT provider, appointment_month, rows_in_month FROM (
                SELECT LEFT(provider, 3) AS provider,
                       DATE_TRUNC('month', appointment_date)::DATE AS appointment_month,
                       COUNT(*) AS rows_in_month
                FROM files
                WHERE LEFT(provider, 3) IN ({in_list}) AND appointment_date IS NOT NULL
                GROUP BY ALL
            )
            QUALIFY ROW_NUMBER() OVER (PARTITION BY provider ORDER BY appointment_month DESC) <= 6
            ORDER BY provider, appointment_month DESC
        """
        with timings.step("Extra check: the last 6 months with data for each provider"):
            cur = conn.execute(monthly)
            mcols = [d[0] for d in cur.description]
            mrows = cur.fetchall()
        print("\nRows per appointment month (latest 6 months that have data, per provider):")
        print_preview(mcols, mrows, limit=40)
    print("\nCompare latest_appointment with the dates in your SQL. If it is EARLIER than the start of")
    print("your date range, the files simply contain no appointments for that period - the query")
    print("is working, the data is not there (yet).")
    print("To compare with Snowflake, run the same providers there and check its latest appointment")
    print("date and latest received date: if Snowflake is later, this datalake folder is behind.")


def main():
    section("PART 3 of 3: run your SQL on the local files (no download)")
    sql_path = find_sql_file()
    sql = load_query(sql_path)
    saved = datetime.fromtimestamp(sql_path.stat().st_mtime)
    print(f"SQL file : {sql_path}")
    print(f"           saved {saved:%Y-%m-%d %H:%M:%S}, {len(sql.splitlines())} lines")
    print("This exact text is what runs on the data:\n")
    print(sql + "\n")

    with timings.step("Check local files"):
        local_files = check_cache()

    with timings.step(f"Start DuckDB and open the {len(local_files)} files as table `files`"):
        conn = duckdb.connect()
        run(conn, "INSTALL orc FROM community")
        run(conn, "LOAD orc")
        make_view(conn, local_files)

    with timings.step(f"Run the SQL from {sql_path.name}"):
        cur = conn.execute(sql)
        columns = [d[0] for d in cur.description]      # read before fetching
        rows = cur.fetchall()
        print(f"  {len(rows)} rows returned")

    with timings.step("Write results files"):
        written = []
        for target in OUTPUT_FILES:
            try:
                path, n = write_results(target, columns, rows)
                written.append(path)
                print(f"  Wrote {n} rows (+ header line) to:\n    {path}  ({path.stat().st_size:,} bytes)")
            except Exception as e:                       # one bad target must not lose the other
                print(f"  FAILED to write {target.name}: {e}")
        if not written:
            raise RuntimeError("Could not write any results file (see the messages above).")

    if rows:
        print("\n--- Preview ---")
        print_preview(columns, rows)
        if len(rows) > EXPECTED_MAX_ROWS:
            print(f"\nNOTE: {len(rows)} rows is more than the ~{EXPECTED_MAX_ROWS} you expected - "
                  "check the grouping in the SQL.")
    else:
        print(f"\nWARNING: your SQL returned 0 rows. It ran fine on all {len(local_files)} files, "
              f"but no row matched its filters, so the results files contain only the header line.")
        if RUN_DIAGNOSTICS_IF_EMPTY:
            diagnose_empty(conn, sql, len(local_files))
        else:
            print("To see what the files contain for your providers, set\n"
                  "RUN_DIAGNOSTICS_IF_EMPTY = True near the top of this script and run it again.")


if __name__ == "__main__":
    run_script(main, timings)