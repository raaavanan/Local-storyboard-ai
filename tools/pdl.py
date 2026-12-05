#!/usr/bin/env python3
"""Parallel ranged downloader: pdl.py URL DEST [THREADS]"""
import os
import sys
import threading

import httpx

url, dest = sys.argv[1], sys.argv[2]
n = int(sys.argv[3]) if len(sys.argv) > 3 else 8

with httpx.Client(timeout=60, follow_redirects=True) as c:
    h = c.head(url)
    size = int(h.headers["content-length"])
    ranges = h.headers.get("accept-ranges", "")
    print(f"{os.path.basename(dest)}: {size/1e9:.2f} GB, ranges={ranges}", flush=True)

part = size // n
bounds = [(i * part, (size - 1 if i == n - 1 else (i + 1) * part - 1)) for i in range(n)]
done = [0] * n
lock = threading.Lock()


def worker(i: int, a: int, b: int) -> None:
    fn = f"{dest}.part{i}"
    have = os.path.getsize(fn) if os.path.exists(fn) else 0
    want = b - a + 1
    if have >= want:
        with lock:
            done[i] = want
        return
    with httpx.Client(timeout=120, follow_redirects=True, http2=False) as c:
        for attempt in range(6):
            try:
                with c.stream("GET", url, headers={"Range": f"bytes={a + have}-{b}"}) as r:
                    r.raise_for_status()
                    with open(fn, "ab") as f:
                        for chunk in r.iter_bytes(1 << 20):
                            f.write(chunk)
                            have += len(chunk)
                            with lock:
                                done[i] = have
                return
            except Exception as e:
                print(f"  part{i} retry {attempt}: {e}", flush=True)


ts = [threading.Thread(target=worker, args=(i, a, b), daemon=True) for i, (a, b) in enumerate(bounds)]
for t in ts:
    t.start()
last = 0
while any(t.is_alive() for t in ts):
    for t in ts:
        t.join(5)
        break
    cur = sum(done)
    print(f"  {cur/1e9:.2f}/{size/1e9:.2f} GB ({cur*100/size:.1f}%)",
          flush=True)

for i in range(n):
    fn = f"{dest}.part{i}"
    if os.path.getsize(fn) != bounds[i][1] - bounds[i][0] + 1:
        raise SystemExit(f"part {i} incomplete")
with open(dest, "wb") as out:
    for i in range(n):
        with open(f"{dest}.part{i}", "rb") as f:
            while chunk := f.read(1 << 22):
                out.write(chunk)
        os.remove(f"{dest}.part{i}")
print(f"done: {dest} ({os.path.getsize(dest)/1e9:.2f} GB)", flush=True)
