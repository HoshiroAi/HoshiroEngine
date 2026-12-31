#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Выбор и локальная регистрация весов. Файлы с одинаковой суммой хранятся один раз."""
from __future__ import annotations
import argparse, contextlib, hashlib, json, os, re, shutil, subprocess, sys, time
from pathlib import Path

if __package__:
    from importlib.resources import files
    _catalog = files(__package__).joinpath("catalog.json")
else:
    _catalog = Path(__file__).with_name("catalog.json")
CAT = json.loads(_catalog.read_text(encoding="utf-8"))
def resolve(name):
    if name in CAT["profiles"]:
        return CAT["profiles"][name]["model"]
    if name not in CAT["models"]:
        raise ValueError(f"неизвестный профиль {name}")
    return name

def paths(name, directory, vision=False, *, draft=True, head=True):
    return {role: Path(directory)/filename for role, filename in CAT["models"][resolve(name)].items()
            if (role != "mmproj" or vision) and (role != "draft" or draft)
            and (role != "draft_head" or (draft and head))}

def drop(f):
    if hasattr(os,"posix_fadvise"):
        with contextlib.suppress(OSError):
            os.posix_fadvise(f.fileno(),0,0,os.POSIX_FADV_DONTNEED)

def verify(path, item):
    if not path.is_file() or path.stat().st_size != item["bytes"]:
        raise ValueError(f"неверная длина {path.name}")
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while piece := f.read(4<<20):
            digest.update(piece)
            if f.tell() % (128<<20)==0:
                drop(f)
        drop(f)
    if digest.hexdigest()!=item["sha256"]:
        raise ValueError(f"неверная SHA-256 {path.name}")

def download(dst, item):
    if shutil.disk_usage(dst.parent).free < item["bytes"] + (12<<30):
        raise RuntimeError("недостаточно места для загрузки")
    url=item["url"]
    if not re.fullmatch(r"https://huggingface.co/YourHighnessLA/[\w.-]+/resolve/[a-f0-9]{40}/[\w.-]+",url) or not url.endswith("/"+dst.name):
        raise ValueError("ожидалась закреплённая ревизия модели")
    part=dst.with_suffix(dst.suffix+".part")
    if part.is_symlink():raise ValueError("символическая ссылка вместо частичного файла")
    curl=str(Path(os.environ["SystemRoot"])/"System32"/"curl.exe") if os.name=="nt" else "curl"
    cmd=[curl,"-q","-fsSL","--proto","=https","--proto-redir","=https","--connect-timeout","20",
         "--speed-time","60","--speed-limit","10240","--continue-at","-","--max-filesize",str(item["bytes"]),
         "--output",str(part),"--",url]
    for i in range(6):
        if part.exists() and part.stat().st_size==item["bytes"]:break
        print(time.strftime("%H:%M:%S"),"Загрузка",dst.name,flush=True)
        with subprocess.Popen(cmd,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL) as p:
            while p.poll() is None:
                try:p.wait(6)
                except subprocess.TimeoutExpired:pass
                if part.is_file():
                    with part.open("rb") as f:drop(f)
                    print(time.strftime("%H:%M:%S"),dst.name,part.stat().st_size,flush=True)
        if p.returncode==0:break
        print("Код curl", p.returncode, flush=True)
        time.sleep(2**i)
    verify(part,item)
    os.link(part,dst)
    part.unlink()

def prepare(names,root,sources,fetch,vision,*,draft=True,head=True):
    seen={}
    root.mkdir(exist_ok=True,parents=True)
    for name in names:
        for dst in paths(name,root,vision,draft=draft,head=head).values():
            item=CAT["files"][dst.name]
            key=item["sha256"]
            if os.path.lexists(dst):
                if key not in seen or not dst.samefile(seen[key]):
                    verify(dst,item)
            else:
                source=seen.get(key)
                if source is None:
                    source=next((d/n for d in sources for n,a in CAT["files"].items()
                                 if a["sha256"]==key and (d/n).is_file()),None)
                    if source is not None:verify(source,item)
                if source is not None:
                    dst.symlink_to(source.resolve(strict=True))
                elif fetch:download(dst,item)
                else:raise FileNotFoundError(dst)
            seen[key]=dst
            print(time.strftime("%H:%M:%S"),"OK",dst.name,flush=True)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("models",nargs="*")
    parser.add_argument("--root",type=Path,required=True)
    parser.add_argument("--source",type=Path,action="append",default=[])
    parser.add_argument("--download",action="store_true")
    parser.add_argument("--vision",action="store_true")
    parser.add_argument("--list",action="store_true")
    args=parser.parse_args()
    if args.list:
        for key,p in CAT["profiles"].items():
            files=paths(key,args.root,args.vision)
            print(key,p["model"],p["context"],"D"+str(p["draft"]),sum(x.is_file() for x in files.values()),"/",len(files))
        return
    if not args.models:parser.error("укажите хотя бы одну модель")
    os.umask(0o077)
    prepare(args.models,args.root,args.source,args.download,args.vision)
if __name__=="__main__":main()
