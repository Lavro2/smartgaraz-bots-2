#!/usr/bin/env python3
"""Supervisor for the resumable Škoda-diely.sk import.
Adopts already running crawl/import processes, restarts them from checkpoints,
reports progress to HQ and copies sync backups off the hosting.
"""
from __future__ import annotations
import argparse, base64, fcntl, gzip, json, os, signal, subprocess, sys, time
from datetime import datetime, timezone
from pathlib import Path

BOT=Path(__file__).resolve().parent
W=Path(os.environ.get("HK103_WORK","/workspace/hk103-skoda"))
sys.path[:0]=[str(BOT),str(W),"/workspace/4cars-hq"]
B=Path("/workspace/backups/hk103-skoda-followup")
STOP=W/"state"/"supervisor.stop"

def log(*a):
    print(datetime.now().strftime("%F %T"),*a,flush=True)

def atomic(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_name(path.name+".tmp")
    tmp.write_bytes(data if isinstance(data,bytes) else data.encode())
    os.replace(tmp,path)

def read_json(path,default=None):
    for _ in range(10):
        try:return json.loads(Path(path).read_text())
        except FileNotFoundError:return default
        except ValueError:time.sleep(.2)
    raise RuntimeError("Unreadable checkpoint: "+str(path))

def processes():
    found={"crawl":[],"import":[],"loop":[]}
    for p in Path("/proc").iterdir():
        if not p.name.isdigit() or int(p.name)==os.getpid():continue
        try:
            args=[x.decode(errors="replace") for x in (p/"cmdline").read_bytes().split(b"\0") if x]
            if not args:continue
            stat=(p/"stat").read_text().rsplit(")",1)[1].split()[0]
            if stat=="Z":continue
        except (OSError,IndexError):continue
        for i,a in enumerate(args[:-1]):
            if Path(a).name=="import_skoda_diely.py" and args[i+1] in ("crawl","import"):
                found[args[i+1]].append(int(p.name))
        if any(Path(a).name=="import_loop.sh" for a in args):
            found["loop"].append(int(p.name))
    return found

def db():
    from db import conn
    return conn()

def set_setting(cur,key,value):
    cur.execute("INSERT INTO settings (skey,svalue) VALUES (%s,%s) ON DUPLICATE KEY UPDATE svalue=VALUES(svalue)",
                (key,json.dumps(value,ensure_ascii=False)))

class Supervisor:
    def __init__(self):
        import import_skoda_diely as M
        from suppliers.skoda_diely import norm_code
        self.M=M; self.norm=norm_code
        self.cat=M.load_catalog()
        self.ids={str(c["id"]) for c in self.cat}
        self.cache={}
        self.created_cache={}
        self.crawl_done=(W/"state"/"crawl-complete.json").exists()
        self.finished=(W/"state"/"import-complete.json").exists()
        self.child={}
        self.next_import=0
        self.last_crawl=0
        self.last_report=0
        self.last_backup=0
        self.idle=0
        self.crawl_retries=0
        self.before={}
        self.was_import=False
        self.was_crawl=False

    def cached(self):
        for e in os.scandir(W/"pages"):
            if not e.name.endswith(".json"):continue
            sid=e.name[:-5]
            if sid not in self.ids:continue
            try:
                st=e.stat()
                old=self.cache.get(sid)
                if old and old[0]==st.st_mtime_ns:continue
                d=json.loads(Path(e.path).read_text())
            except (OSError,ValueError):continue
            self.cache[sid]=(st.st_mtime_ns,{
                "oe":self.norm(d.get("oe") or ""),
                "urls":[u for u in (d.get("url"),d.get("sitemap_url")) if u],
                "gone":bool(d.get("gone")),
                "valid":bool(d.get("oe")) and d.get("price_vat") not in (None,0),
                "mtime":st.st_mtime})
        return self.cache

    def launch(self,kind,args):
        log("starting",kind," ".join(args))
        f=open(W/("crawl3.log" if kind=="crawl" else "import_loop.log"),"ab",buffering=0)
        p=subprocess.Popen([sys.executable,"-u","import_skoda_diely.py",*args],cwd=str(BOT),
                           stdout=f,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,start_new_session=True)
        f.close()
        self.child[kind]=p
        return p

    def repair_cache(self):
        # Only called when no crawler is running.
        for sid in self.ids:
            p=W/"pages"/(sid+".json")
            if not p.exists():continue
            try:json.loads(p.read_text())
            except (OSError,ValueError):
                dest=B/"corrupt-cache"/(sid+"-"+str(int(time.time()))+".json")
                dest.parent.mkdir(parents=True,exist_ok=True)
                os.replace(p,dest)
                log("moved corrupt cache",sid)

    def report(self):
        cache=self.cached()
        c=db()
        try:
            cur=c.cursor()
            cur.execute("SELECT product_id,supplier_code,url,match_type FROM sg_supplier_sources WHERE supplier='koda-diely-sk'")
            sources=cur.fetchall()
            source_urls={r["url"] for r in sources}
            source_codes={self.norm(r["supplier_code"] or "") for r in sources}
            cur.execute("SELECT sku,JSON_LENGTH(JSON_EXTRACT(raw,'$.images')) AS n FROM wc_products WHERE supplier='koda-diely-sk' AND status<>'trash'")
            shop=cur.fetchall()
            no_photo=sum(1 for r in shop if not r["n"])
            imported=read_json(W/"state"/"imported.json",{})
            # Persist checkpoint on hosting, outside the box.
            cp=W/"state"/"last-remote-checkpoint"
            raw=json.dumps(imported,sort_keys=True).encode()
            z=gzip.compress(raw,compresslevel=6,mtime=0)
            marker=str(len(imported))+":"+__import__("hashlib").sha256(raw).hexdigest()
            if not cp.exists() or cp.read_text()!=marker:
                set_setting(cur,"ms_import_checkpoint",{"count":len(imported),"gzip":base64.b64encode(z).decode(),
                                                       "updated":datetime.now(timezone.utc).isoformat()})
            batch_at=(W/"state"/"import_summary_apply.json")
            last_batch=batch_at.stat().st_mtime if batch_at.exists() else 0
            processed=0; failed=0
            for sid,(_,d) in cache.items():
                if (sid in imported or d["gone"] or any(u in source_urls for u in d["urls"])
                    or (d["oe"] and d["oe"] in source_codes and d["mtime"]<=last_batch)):
                    processed+=1
                elif not d["valid"] and d["mtime"]<=last_batch:
                    processed+=1;failed+=1
                elif self.finished:
                    processed+=1
            pr=processes()
            running=bool(pr["crawl"] or pr["import"] or pr["loop"])
            if self.finished:msg="Import celého katalógu je dokončený."
            else:msg=("Sťahovanie katalógu beží" if pr["crawl"] else ("Sťahovanie dokončené" if self.crawl_done else "Sťahovanie čaká na opätovné spustenie"))
            progress={"total":len(self.cat),"downloaded":len(cache),"processed":min(processed,len(self.cat)),
                      "failed":failed,"no_photo":no_photo,"running":running,"message":msg,
                      "updated":datetime.now(timezone.utc).isoformat()}
            for f in sorted(Path("/workspace/backups/hk103-skoda").glob("import-created-*.json")):
                try:
                    mt=f.stat().st_mtime_ns
                    if f.name not in self.created_cache or self.created_cache[f.name][0]!=mt:
                        self.created_cache[f.name]=(mt,{int(x["id"]):x.get("status") for x in json.loads(f.read_text())})
                except (OSError,ValueError):continue
            records={}
            for _,items in self.created_cache.values():records.update(items)
            known=[records[int(pid)] for pid in imported.values() if int(pid) in records]
            set_setting(cur,"ms_import_counts",{"created":len(imported),"published":sum(x=="publish" for x in known)})
            if not no_photo:
                progress["no_photo"]=len(imported)
            else:
                progress["no_photo"]=no_photo+max(0,len(imported)-len(shop))
            set_setting(cur,"ms_progress",progress)
            # Copy hosting backups to the box for an independent copy.
            folder=B/"sync-backups";folder.mkdir(parents=True,exist_ok=True)
            existing=[int(p.stem) for p in folder.glob("*.json") if p.stem.isdigit()]
            after=max(existing,default=0)
            while True:
                cur.execute("SELECT * FROM sg_supplier_sync_backups WHERE id>%s ORDER BY id LIMIT 100",(after,))
                rows=cur.fetchall()
                if not rows:break
                for r in rows:
                    data=json.dumps(r,default=str,ensure_ascii=False).encode()
                    dest=folder/(str(r["id"])+".json")
                    atomic(dest,data)
                    if dest.read_bytes()!=data:raise RuntimeError("Backup copy mismatch")
                    after=int(r["id"])
            c.commit()
            atomic(cp,marker)
            atomic(W/"state"/"progress.json",json.dumps(progress,ensure_ascii=False,indent=1))
            return progress
        finally:c.close()

    def copy_crawl_backup(self):
        # Compressed snapshots of the downloaded catalog allow recovery if the box is replaced.
        import tarfile,io
        dest=B/"catalog-checkpoint.tar.gz"
        tmp=B/"catalog-checkpoint.tmp"
        with tarfile.open(tmp,"w:gz",compresslevel=3) as t:
            for p in sorted((W/"pages").glob("*.json")):
                try:t.add(p,arcname="pages/"+p.name)
                except FileNotFoundError:pass
            for name in ["imported.json","priority_ids.json","new_original_ids.json"]:
                p=W/"state"/name
                if p.exists():t.add(p,arcname="state/"+name)
            if (W/"sitemap.xml").exists():t.add(W/"sitemap.xml",arcname="sitemap.xml")
        with tarfile.open(tmp,"r:gz") as t:
            if not t.getmembers():raise RuntimeError("Empty catalog backup")
        os.replace(tmp,dest)

    def tick(self):
        for k,p in list(self.child.items()):
            if p.poll() is not None:
                log(k,"exited",p.returncode)
                del self.child[k]
        pr=processes();now=time.time()
        imported=read_json(W/"state"/"imported.json",{})
        cache=self.cached()

        if self.was_crawl and not pr["crawl"]:
            if len(cache)>=len(self.ids):
                self.crawl_done=True
                atomic(W/"state"/"crawl-complete.json",json.dumps({"finished":now}))
                log("crawl complete")
            else:
                self.last_crawl=now+120
        if not pr["crawl"] and not self.crawl_done:
            if len(cache)>=len(self.ids):
                self.crawl_done=True
                atomic(W/"state"/"crawl-complete.json",json.dumps({"finished":now}))
            elif now>=self.last_crawl:
                self.repair_cache()
                self.launch("crawl",["crawl","--priority","--new-first","--delay","2"])
                pr=processes()

        importing=bool(pr["import"] or pr["loop"])
        if self.was_import and not importing:
            if len(imported)<=self.before.get("import",len(imported)):
                self.idle+=1
                self.next_import=now+300
            else:
                self.idle=0
        if not importing and not self.finished and now>=self.next_import:
            if self.crawl_done and self.idle>=2:
                self.finished=True
                atomic(W/"state"/"import-complete.json",json.dumps({"finished":now,"created":len(imported)}))
                log("import complete")
            else:
                self.before["import"]=len(imported)
                self.launch("import",["import","--limit","200","--apply"])
        pr=processes()
        self.was_import=bool(pr["import"] or pr["loop"])
        if self.was_import and "import" not in self.before:
            self.before["import"]=len(imported)
        self.was_crawl=bool(pr["crawl"])

def restore_missing():
    p=W/"state"/"imported.json"
    if p.exists():return
    c=db()
    try:
        cur=c.cursor()
        cur.execute("SELECT svalue FROM settings WHERE skey='ms_import_checkpoint'")
        r=cur.fetchone()
        if r:
            d=json.loads(r["svalue"])
            raw=gzip.decompress(base64.b64decode(d["gzip"]))
            json.loads(raw);atomic(p,raw)
            log("restored checkpoint from HQ",d.get("count"))
    finally:c.close()

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--report-only",action="store_true")
    ap.add_argument("--status",action="store_true")
    a=ap.parse_args()
    if a.status:
        print(json.dumps(processes()));return 0
    (W/"state").mkdir(parents=True,exist_ok=True)
    lock=None
    if not a.report_only:
        lock=open(W/"state"/"supervisor.lock","w")
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            log("supervisor already running");return 0
    restore_missing()
    s=Supervisor()
    if a.report_only:
        print(json.dumps(s.report(),ensure_ascii=False));return 0
    log("supervisor started",os.getpid(),"adopted",processes())
    while not STOP.exists():
        try:s.tick()
        except Exception as e:log("tick error",type(e).__name__,str(e)[:300])
        now=time.time()
        if now-s.last_report>=60 or (s.finished and s.last_report<time.time()):
            try:s.report()
            except Exception as e:log("report error",type(e).__name__,str(e)[:300])
            s.last_report=time.time()
        if now-s.last_backup>=3600:
            try:s.copy_crawl_backup()
            except Exception as e:log("backup error",type(e).__name__,str(e)[:300])
            s.last_backup=time.time()
        if s.finished:break
        time.sleep(15)
    log("supervisor stopped")
    return 0

if __name__=="__main__":
    sys.exit(main())
