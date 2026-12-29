"""Fetch a resumable snapshot of GameBanana's public SSBU index. No mod downloads."""
import concurrent.futures as pool
import json
import math
import os
from pathlib import Path
import sys
from threading import Lock
import time
from urllib.request import Request, urlopen
from urllib.error import HTTPError

PAGE = ("https://gamebanana.com/apiv6/Mod/ByGame?_nPage={}&_nPerpage=50&_aGameRowIds%5B%5D=6498"
        "&_sOrderBy=_idRow,ASC&_csvProperties=_idRow,_sName,_aGame,_aFiles,_aRequirements,_aCategory,"
        "_aRootCategory,_tsDateUpdated,_bIsNsfw,_aAlternateFileSources,_bIsObsolete")
META = ("_idRow", "_tsDateUpdated", "_bIsNsfw", "_bIsObsolete", "_aRequirements")
FILE = ("_idRow", "_sFile", "_nFilesize", "_tsDateAdded", "_sDescription", "_sDownloadUrl", "_sMd5Checksum", "_sAvResult",
        "_bIsArchived", "_bHasContents", "_sAnalysisState", "_sAnalysisResult")
lock = Lock()
earliest = 0.0


def compact(row):
    assert str(row["_aGame"]["_idRow"]) == "6498"
    out = {key: row.get(key) for key in META}
    out["_sName"] = "" if row.get("_bIsNsfw") else row.get("_sName", "")
    out["category"] = (row.get("_aRootCategory") or {}).get("_sName")
    out["sub"] = (row.get("_aCategory") or {}).get("_sName")
    out["alternatives"] = bool(row.get("_aAlternateFileSources"))
    out["_aFiles"] = [{k: f.get(k) for k in FILE} for f in row.get("_aFiles") or [] if isinstance(f,dict)]
    return out


def fetch(folder, page):
    global earliest
    dest = folder / f"page-{page:04d}.json"
    if dest.exists():
        return json.loads(dest.read_text(encoding="utf8"))["count"]
    for i in range(5):
        with lock:
            time.sleep(max(0.0, earliest-time.monotonic()))
            earliest = time.monotonic()+0.85
        try:
            req = Request(PAGE.format(page), headers={"Accept":"application/json",
                          "User-Agent":"SmashStation-Ultimate/1.0.6 (compatibility check)"})
            with urlopen(req, timeout=35) as res:
                count = int(res.headers["x-gbapi-metadata_nrecordcount"])
                data = json.load(res)
            if not isinstance(data,list) or (len(data) != 50 and page*50 < count):
                raise ValueError("unexpected page")
            rows = [compact(r) for r in data]
            ids = [r["_idRow"] for r in rows]
            if ids != sorted(set(ids)):
                raise ValueError("unexpected record order")
            dest.with_suffix(".tmp").write_text(json.dumps({"count":count,"rows":rows},ensure_ascii=True),encoding="utf8")
            os.replace(dest.with_suffix(".tmp"),dest)
            return count
        except HTTPError as exc:
            if exc.code == 429:
                wait = int(exc.headers.get("Retry-After","60"))
                with lock:
                    earliest = max(earliest,time.monotonic()+max(wait,30))
            elif exc.code < 500:
                raise
        except (OSError, ValueError, KeyError) as err:
            if i==4:
                raise
        time.sleep(2**(i+1))
    raise RuntimeError("page unavailable")


def main(folder):
    folder.mkdir(exist_ok=True,parents=True)
    count = fetch(folder, 1)
    n = math.ceil(count/50)
    print(count,"submissions across",n,"pages",flush=True)
    missing = []
    with pool.ThreadPoolExecutor(max_workers=3) as workers:
        tasks = {workers.submit(fetch,folder,p):p for p in range(2,n+1)}
        for i,task in enumerate(pool.as_completed(tasks),2):
            if task.exception():
                print("Page",tasks[task],type(task.exception()).__name__,str(task.exception())[:80],flush=True)
                missing.append(tasks[task])
            if i%25 == 0: print("Processed",i,flush=True)
    if missing:
        sys.exit("Missing: "+str(missing))
    rows=[r for p in sorted(folder.glob("page-*.json")) for r in json.loads(p.read_text(encoding="utf8"))["rows"]]
    print("Expected",count,"read",len(rows),"unique",len(set(r["_idRow"] for r in rows)),flush=True)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
