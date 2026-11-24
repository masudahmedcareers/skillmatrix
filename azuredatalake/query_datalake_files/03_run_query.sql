"""
03_run_query.py - run your SQL file once over the downloaded files and write the result file.

Settings are in 01_test_connection.py. Needs no network: it reads ./files_cache (see 02_download_files.py).
Inside your SQL the data is the table `files` with the short column names from COLUMNS
(provider, received_date, appointment_date) plus source_file (which file a row came from).
"""
import csv
import json
import sys
from datetime import datetime
from importlib import import_module

try:
    S = import_module("01_test_connection")          # holds the settings (and sets the time-zone path)
except ModuleNotFoundError:
    sys.exit("01_test_connection.py must be in this folder: it holds the settings.")
import duckdb


def sql_text(path):
    try:
        text = path.read_text(encoding="utf-8-sig")  # also copes with a Notepad byte-order mark
    except UnicodeDecodeError:
        text = path.read_text(encoding="cp1252")
    text = text.strip()
    while text.endswith(";"):
        text = text[:-1].rstrip()
    if not text:
        sys.exit(f"{path.name} is empty.")
    return text


def write_result(path, header, rows):
    """Write the file, then read it back and check the row count. Opened in Excel? Use a new name."""
    def dump(p):
        with open(p, "w", newline="", encoding="utf-8-sig") as f:      # BOM so Excel reads it correctly
            writer = csv.writer(f)
            writer.writerow(header)
            writer.writerows(rows)

    try:
        dump(path)
    except PermissionError:
        path = path.with_name(f"{path.stem}_{datetime.now():%Y%m%d_%H%M%S}{path.suffix}")
        print(f"  The result file is locked (open in Excel?). Writing {path.name} instead.")
        dump(path)
    with open(path, newline="", encoding="utf-8-sig") as f:
        in_file = sum(1 for _ in csv.reader(f)) - 1
    if in_file != len(rows):
        raise RuntimeError(f"Check failed: the query returned {len(rows)} rows but {path} has {in_file}.")
    return path


def main():
    sql_path = S.BASE_DIR / S.SQL_FILE
    if not sql_path.exists():
        sys.exit(f"SQL file not found: {sql_path} (the name is SQL_FILE in 01_test_connection.py)")
    sql = sql_text(sql_path)
    print(f"SQL file: {sql_path} (saved {datetime.fromtimestamp(sql_path.stat().st_mtime):%Y-%m-%d %H:%M})")
    print("This exact text is run on the data:\n\n" + sql + "\n")

    files = sorted(S.cache_dir().glob("*" + S.EXT))
    if not files:
        sys.exit(f"No {S.EXT} files in {S.CACHE_DIR}. Run 02_download_files.py first.")
    if S.MANIFEST.exists():                             # same files, same sizes as the last complete download?
        want = json.loads(S.MANIFEST.read_text(encoding="utf-8"))
        if {p.name: p.stat().st_size for p in files} != want:
            sys.exit(f"{S.CACHE_DIR.name} does not match the last complete download "
                     f"({len(files)} files here, {len(want)} expected). Run 02_download_files.py.")
    else:
        print("NOTE: no download manifest yet, so completeness cannot be checked (running 02 once creates it).")
    print(f"Using {len(files)} {S.EXT} files, {sum(p.stat().st_size for p in files) / 1e9:.2f} GB")

    with S.step("Open the files as the table `files`"):
        conn = duckdb.connect()
        if S.FILE_TYPE == "orc":
            conn.execute("INSTALL orc FROM community")
            conn.execute("LOAD orc")

        def quote(name):
            return '"' + name.replace('"', '""') + '"'

        columns = ", ".join(f"{quote(raw)} AS {short}" for raw, short in S.COLUMNS.items())
        one_per_file = [          # one read per file: the ORC reader's wildcard only reads the first file
            f"SELECT {columns}, '{p.name.replace(chr(39), chr(39) * 2)}' AS source_file FROM "
            + S.READERS[S.FILE_TYPE].format(p.as_posix().replace("'", "''"))
            for p in files]
        conn.execute("CREATE OR REPLACE VIEW files AS\n" + "\nUNION ALL\n".join(one_per_file))

    with S.step("Run your SQL"):
        cur = conn.execute(sql)
        header = [d[0] for d in cur.description]        # read before fetching
        rows = cur.fetchall()
        print(f"  {len(rows)} rows returned")

    with S.step("Write the result file"):
        out = write_result(S.BASE_DIR / S.OUTPUT_FILE, header, rows)
        print(f"  Wrote {len(rows)} rows (plus the header line) to {out}")

    if rows:
        print("\nFirst rows:\n  " + " | ".join(header))
        for r in rows[:10]:
            print("  " + " | ".join("" if v is None else str(v) for v in r))
    else:
        print("\n0 rows: nothing in the files matches the providers/dates in your SQL. The result file has only the header.")


if __name__ == "__main__":
    S.run(main)