"""Read public filename lists for stage packs and representative layouts. No binary content."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import time
from urllib.request import Request, urlopen
from urllib.error import HTTPError

def candidates(folder, varied=False):
    index = []
    categories = {}
    for page in sorted(folder.glob("page-*.json")):
        for mod in json.loads(page.read_text(encoding="utf8"))["rows"]:
            if mod.get("_bIsNsfw"):
                continue
            for f in mod["_aFiles"]:
                ident = str(f.get("_idRow"))
                if (not f.get("_bHasContents") or f.get("_bIsArchived") or f.get("_sAvResult") not in ("clean","",None)
                        or not ident.isdecimal() or len(ident) > 10):
                    continue
                seed = hashlib.sha256(ident.encode()).hexdigest()
                if varied:
                    # Include the reported packs, then interleave categories.
                    if mod["_idRow"] in (425829, 440768, 650256):
                        index.append((-1, seed, ident))
                    else:
                        categories.setdefault(mod["category"], []).append((seed, ident))
                else:
                    priority = 0 if mod["category"] == "Stages" else 1 if mod.get("_aRequirements") else 2
                    index.append((priority, seed, ident))
    for choices in categories.values():
        index.extend((n, seed, ident) for n, (seed, ident) in enumerate(sorted(choices)))
    return [i for _, _, i in sorted(index)]


def run(folder, limit, watch, varied):
    out = folder / "lists"
    out.mkdir(exist_ok=True)
    prev = set()
    jobs = []
    done = 0
    refreshed = -1
    last_request = 0
    errors = 0
    while done < limit:
        if refreshed < 0 or (watch and refreshed+16 <= time.monotonic()):
            exists = {p.stem for p in out.glob("*.txt")}
            jobs = [i for i in candidates(folder, varied) if i not in prev and i not in exists]
            refreshed = time.monotonic()
        if not jobs or (out.parent/"pause").exists():
            break
        ident = jobs.pop(0)
        prev.add(ident)
        url = "https://gamebanana.com/apiv13/File/" + ident + "/RawFileList"
        try:
            time.sleep(max(0, last_request+1.1-time.monotonic()))
            last_request = time.monotonic()
            req = Request(url,headers={"User-Agent":"SmashStation-Ultimate/1.0.6 (compatibility check)","Accept":"text/plain"})
            with urlopen(req, timeout=15) as resp:
                if resp.headers.get_content_type() != "text/plain":
                    continue
                stream = gzip.GzipFile(fileobj=resp) if resp.headers.get("Content-Encoding") == "gzip" else resp
                data = stream.read(4*1024*1024+1)
            if 0 < len(data) <= 4*1024*1024 and b"\0" not in data:
                (out / (ident+".txt")).write_bytes(data)
                done += 1
                if done % 50 == 0:
                    print("File lists read",done,flush=True)
            errors = 0
        except HTTPError as e:
            if e.code in (429,403):
                print("Received",e.code,"pausing")
                break
            errors += 1
        except OSError:
            errors += 1
        if errors >= 4:
            break
        if not watch and not jobs:
            break
    print("File lists read",done,"of",len(prev),"attempts")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder",type=Path)
    parser.add_argument("--limit",type=int,default=100)
    parser.add_argument("--watch",action="store_true")
    parser.add_argument("--varied",action="store_true")
    args = parser.parse_args()
    run(args.folder,args.limit,args.watch,args.varied)
