#!/usr/bin/env python3
"""Scheduled refresh through HQ: Škoda-diely.sk prices/stock and fastest in-stock supplier.
HQ owns the persistent checkpoints, database lock, backups and verification.
Public repository: print only aggregate counts.
"""
import argparse, json, os, sys, time
import urllib.request, urllib.error

URL="https://hq.smartgaraz.sk/api/sync/multi-suppliers"

def call(body=None):
    token=os.environ.get("HQ_SYNC_TOKEN","").strip()
    if not token:raise RuntimeError("HQ_SYNC_TOKEN is missing")
    data=None if body is None else json.dumps(body).encode()
    req=urllib.request.Request(URL,data=data,method="GET" if body is None else "POST",
        headers={"Authorization":"Bearer "+token,"Content-Type":"application/json","User-Agent":"smartgaraz-bot"})
    with urllib.request.urlopen(req,timeout=180) as r:
        return json.loads(r.read().decode())

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--minutes",type=float,default=30)
    ap.add_argument("--limit",type=int,default=0)
    ap.add_argument("--dry",action="store_true")
    a=ap.parse_args()
    deadline=time.time()+max(1,a.minutes)*60
    total={"runs":0,"skoda_checked":0,"skoda_refreshed":0,"price_changes":0,"availability_changes":0,"errors":0}
    failures=0
    idle=0
    while time.time()<deadline:
        size=20
        if a.limit:size=min(size,max(1,a.limit-total["skoda_checked"]))
        try:
            r=call({"action":"run","trigger":"github","limit":size,"dry":a.dry})
            failures=0
        except (urllib.error.URLError,TimeoutError) as e:
            failures+=1
            print("HQ request failed:",getattr(e,"code",type(e).__name__),flush=True)
            if failures>=3:return 1
            time.sleep(15);continue
        if r.get("busy"):
            time.sleep(15);continue
        sk=r.get("skoda") or {};fa=r.get("fastest") or {}
        total["runs"]+=1
        total["skoda_checked"]+=int(sk.get("checked",0))
        total["skoda_refreshed"]+=int(sk.get("refreshed",0))
        total["price_changes"]+=int(sk.get("price_changes",0))
        total["availability_changes"]+=int(fa.get("changed",0))
        total["errors"]+=len(r.get("errors") or [])
        print(json.dumps(total),flush=True)
        if a.dry or (a.limit and total["skoda_checked"]>=a.limit):break
        if sk.get("paused"):break
        # Advance the other-supplier and fastest cursors even when no Skoda page is due.
        if not sk.get("checked"):
            idle+=1
            if idle>=10:break
        else:
            idle=0
        if total["errors"]>=20 and not total["skoda_refreshed"]:return 1
        time.sleep(3)
    print(json.dumps(total),flush=True)
    return 0

if __name__=="__main__":
    sys.exit(main())
