"""Stable local update protocol shared by the launcher and bot (no Discord dependency)."""
import io
import fcntl
import json
import os
import re
import shlex
import sqlite3
import subprocess
import tarfile
import tempfile
import time
import uuid
from contextlib import closing, contextmanager
from pathlib import Path, PurePosixPath

REPOSITORY = "https://github.com/NokMyo/maplebot.git"
REMOTE_REF = "refs/maplebot/available"
ROLLBACK_SECONDS = 86400
PROTOCOL_VERSION = 1
SHA = re.compile(r"[0-9a-f]{40}")

class UpdateError(RuntimeError):
    pass

def revision(value):
    if not isinstance(value,str) or not SHA.fullmatch(value):
        raise UpdateError("올바르지 않은 버전 식별자")
    return value

def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None

def write_json(path, value, exclusive=False):
    path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    fd,temp=tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd,"w",encoding="utf-8") as f:
            json.dump(value,f,ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        if exclusive:
            os.link(temp,path)
        else:
            os.replace(temp,path)
    finally:
        Path(temp).unlink(missing_ok=True)

def initial_state(active):
    revision(active)
    return {"active":active,"initial":active,"previous":None,"rollback_until":0,
            "pending":None,"result":None}

def rollback_target(state,now):
    previous=state.get("previous")
    if not previous or previous==state["active"] or now>=state.get("rollback_until",0):
        raise UpdateError("복구 가능한 이전 버전이 없거나 24시간이 지났습니다.")
    return revision(previous)

def is_owner(user,owner):
    return type(user) is int and type(owner) is int and user>0 and user==owner

class Control:
    def __init__(self, directory):
        self.directory=Path(directory).resolve()
        self.directory.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.state=self.directory/"state.json"
        self.request=self.directory/"request.json"
        self.ready=self.directory/"ready.json"
        self.ack=self.directory/"notified.json"
        self.releases=self.directory/"releases"
    def load(self):
        state=read_json(self.state)
        if not isinstance(state,dict):
            raise UpdateError("런처 상태가 없습니다. 시작 명령을 확인하세요.")
        revision(state["active"]); revision(state["initial"])
        return state
    def save(self,state):
        write_json(self.state,state)
    @contextmanager
    def locked(self):
        with (self.directory/"control.lock").open("a") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            yield
    def queue(self,kind,user,owner,now=None):
        if not is_owner(user,owner):
            raise UpdateError("봇 소유자만 실행할 수 있습니다.")
        if kind not in ("update","rollback"): raise UpdateError("잘못된 요청")
        now=time.time() if now is None else now
        with self.locked():
            state=self.load()
            if state.get("pending") or self.request.exists():
                raise UpdateError("이미 업데이트 또는 복구가 진행 중입니다.")
            if kind=="rollback": rollback_target(state,now)
            req={"id":uuid.uuid4().hex,"kind":kind,"user":user,"queued_at":now}
            try:
                write_json(self.request,req,exclusive=True)
            except FileExistsError:
                raise UpdateError("이미 업데이트 또는 복구가 진행 중입니다.") from None
            return req
    def claim(self):
        with self.locked():
            req=read_json(self.request)
            if req is None: return None
            if (not isinstance(req,dict) or req.get("kind") not in ("update","rollback")
                or not isinstance(req.get("id"),str) or type(req.get("user")) is not int):
                raise UpdateError("잘못된 업데이트 요청")
            state=self.load()
            if state.get("pending"): raise UpdateError("이미 진행 중인 요청")
            state["pending"]={**req,"phase":"prepare"}
            self.save(state)
            self.request.unlink(missing_ok=True)
            return req
    def finish(self,state,req,success,message):
        state["pending"]=None
        state["result"]={"id":req["id"],"user":req["user"],"success":success,"message":message}
        self.save(state)
    def release(self,sha):
        return self.releases/revision(sha)

def read_config(root,environ=None):
    root=Path(root).resolve()
    env=dict(os.environ if environ is None else environ)
    config=root/".env"
    if config.exists():
        allowed={"DISCORD_TOKEN","NEXON_API_KEY","MAPLEBOT_DB"}
        for line in config.read_text(encoding="utf-8").splitlines():
            key,sep,value=line.strip().removeprefix("export ").partition("=")
            if not sep or key.strip() not in allowed: continue
            words=shlex.split(value,comments=True,posix=True)
            if len(words)>1: raise UpdateError(".env 값에 공백이 있다면 따옴표로 감싸세요.")
            env.setdefault(key.strip(),words[0] if words else "")
    path=Path(env.get("MAPLEBOT_DB") or "data/maplebot.db").expanduser()
    env["MAPLEBOT_DB"]=str((root/path).resolve())
    # Never allow the working-directory import order to replace a selected release.
    env.pop("PYTHONPATH",None); env.pop("PYTHONHOME",None)
    return env

def build_env():
    env=dict(os.environ)
    for key in ("DISCORD_TOKEN","NEXON_API_KEY","MAPLEBOT_DB","MAPLEBOT_UPDATE_ROOT",
                "MAPLEBOT_RELEASE_SHA","MAPLEBOT_BOOT_ID","PYTHONPATH","PYTHONHOME"):
        env.pop(key,None)
    env.update(GIT_TERMINAL_PROMPT="0",PIP_DISABLE_PIP_VERSION_CHECK="1")
    return env

def run_checked(args,cwd,timeout=60,stage="명령"):
    try:
        result=subprocess.run(args,cwd=cwd,env=build_env(),stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout,check=True)
        return result.stdout
    except (OSError,subprocess.SubprocessError):
        # No command line, credentials, pip index URLs or remote output in chat.
        raise UpdateError(f"{stage} 실패 (서버 콘솔 및 설정 확인)") from None

class GitRelease:
    def __init__(self,root,remote=REPOSITORY):
        self.root=Path(root).resolve(); self.remote=remote
    def git(self,*args,timeout=60):
        return run_checked(["git","-C",str(self.root),*args],self.root,timeout,"Git")
    def head(self):
        return revision(self.git("rev-parse","HEAD").decode().strip())
    def fresh_head(self):
        if self.git("status","--porcelain","--untracked-files=no").strip():
            raise UpdateError("추적 파일에 로컬 수정이 있습니다. 키는 .env로 옮긴 뒤 깨끗한 checkout에서 시작하세요.")
        return self.head()
    def latest(self):
        self.git("fetch","--no-tags",self.remote,f"+refs/heads/main:{REMOTE_REF}",timeout=45)
        return revision(self.git("rev-parse",REMOTE_REF).decode().strip())
    def version(self,sha):
        value=self.git("show",f"{revision(sha)}:VERSION").decode().strip()
        if not re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][A-Za-z0-9.-]+)?",value):
            raise UpdateError("VERSION 형식 오류")
        return value
    def require_forward(self,active,target):
        self.git("merge-base","--is-ancestor",revision(active),revision(target))
    def export(self,sha,destination):
        destination=Path(destination)
        archive=self.git("archive","--format=tar",revision(sha))
        destination.mkdir(parents=True,exist_ok=False)
        with tarfile.open(fileobj=io.BytesIO(archive),mode="r:") as tar:
            for member in tar:
                path=PurePosixPath(member.name)
                if (path.is_absolute() or ".." in path.parts or not path.parts
                    or path.parts[0] in {".env",".updates",".venv","data",".git"}):
                    raise UpdateError("안전하지 않은 릴리스 경로")
                target=destination.joinpath(*path.parts)
                if member.isdir():
                    target.mkdir(parents=True,exist_ok=True)
                elif member.isfile():
                    target.parent.mkdir(parents=True,exist_ok=True)
                    with tar.extractfile(member) as src, target.open("xb") as dst:
                        dst.write(src.read())
                else:
                    raise UpdateError("릴리스에 지원하지 않는 파일이 있습니다.")

def copy_db(source,destination):
    source,destination=Path(source),Path(destination)
    if not source.is_file(): raise UpdateError("DB 백업 원본이 없습니다.")
    destination.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    # SQLite backup API handles WAL and does not copy a live database as raw bytes.
    fd=os.open(destination,os.O_CREAT|os.O_WRONLY,0o600); os.close(fd)
    with closing(sqlite3.connect(source.resolve().as_uri()+"?mode=ro",uri=True)) as src, closing(sqlite3.connect(destination)) as dst:
        src.backup(dst)
