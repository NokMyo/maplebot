"""Stable Linux supervisor. MCSManager starts this file, not the updatable worker."""
import ctypes
import fcntl
import os
import shutil
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path

from maplebot.update_control import (Control, GitRelease, UpdateError, ROLLBACK_SECONDS,
    initial_state, rollback_target, read_config, read_json, write_json, run_checked,
    copy_db, SHA)

def protect_worker(parent_pid,libc):
    # Linux PR_SET_PDEATHSIG: stop an orphan even when MCSManager kills the parent alone.
    if libc.prctl(1,signal.SIGTERM,0,0,0)!=0 or os.getppid()!=parent_pid:
        os._exit(125)

class Supervisor:
    def __init__(self,root,env,repo=None,ready_timeout=120,settle=3):
        self.root=Path(root).resolve()
        self.env=dict(env)
        self.control=Control(self.root/".updates")
        self.repo=repo or GitRelease(self.root)
        self.db=Path(env["MAPLEBOT_DB"])
        self.backup=self.control.directory/"db-backup.sqlite3"
        self.worker=None; self.boot=None; self.stopping=False
        self.ready_timeout=ready_timeout; self.settle=settle

    def initialize(self):
        if not self.control.state.exists():
            sha=self.repo.fresh_head()
            release=self.control.release(sha)
            if release.exists(): shutil.rmtree(release)
            self.repo.export(sha,release)
            self.repo.version(sha)
            write_json(release/".prepared.json",{"sha":sha})
            self.control.save(initial_state(sha))
        state=self.control.load()
        pending=state.get("pending")
        if pending:
            # The committed active version was not changed until the candidate became ready.
            if pending.get("phase")=="trial" and pending.get("backup"):
                copy_db(self.backup,self.db)
            self.control.request.unlink(missing_ok=True)
            self.control.finish(state,pending,False,"중단된 작업을 취소하고 이전 실행 버전을 복구했습니다.")
        self.check_release(state["active"])

    def check_release(self,sha):
        release=self.control.release(sha)
        if read_json(release/".prepared.json")!={"sha":sha}:
            raise UpdateError("검증된 릴리스 폴더가 없습니다.")
        return release

    def prepare(self,sha):
        release=self.control.release(sha)
        if release.exists():
            if read_json(release/".prepared.json")=={"sha":sha}:
                return
            shutil.rmtree(release)
        try:
            self.repo.export(sha,release)
            self.repo.version(sha)
            run_checked([sys.executable,"-m","venv",str(release/".venv")],release,120,"가상환경 생성")
            python=str(release/".venv/bin/python")
            run_checked([python,"-m","pip","install","--no-input","-r","requirements.txt"],release,300,"라이브러리 설치")
            if self.stopping: raise UpdateError("런처 종료 요청")
            run_checked([python,"-m","pip","check"],release,30,"의존성 검사")
            run_checked([python,"-m","compileall","-q","maplebot"],release,60,"컴파일 검사")
            run_checked([python,"-m","unittest","discover","-s","tests","-q"],release,120,"자동 테스트")
            run_checked([python,"-c","from maplebot.update_control import PROTOCOL_VERSION; assert PROTOCOL_VERSION == 1; import maplebot.bot"],release,30,"런처 호환성 검사")
            write_json(release/".prepared.json",{"sha":sha})
        except BaseException:
            if release.exists(): shutil.rmtree(release)
            raise

    def start_child(self,sha):
        release=self.check_release(sha)
        state=self.control.load()
        python=Path(sys.executable) if sha==state["initial"] else release/".venv/bin/python"
        self.boot=uuid.uuid4().hex
        self.control.ready.unlink(missing_ok=True)
        env={**self.env,"MAPLEBOT_UPDATE_ROOT":str(self.control.directory),
             "MAPLEBOT_RELEASE_SHA":sha,"MAPLEBOT_BOOT_ID":self.boot}
        print(f"봇 실행: {self.repo.version(sha)} ({sha[:7]})",flush=True)
        parent_pid=os.getpid()
        libc=ctypes.CDLL(None,use_errno=True)
        self.worker=subprocess.Popen([str(python),"-u","-m","maplebot.bot"],cwd=release,env=env,
                                     preexec_fn=lambda:protect_worker(parent_pid,libc))
 
    def wait_ready(self):
        deadline=time.monotonic()+self.ready_timeout
        ready_since=None
        while not self.stopping and time.monotonic()<deadline:
            if not self.worker or self.worker.poll() is not None: return False
            ready=read_json(self.control.ready)
            if ready and ready.get("boot")==self.boot:
                if ready_since is None: ready_since=time.monotonic()
                if time.monotonic()-ready_since>=self.settle: return True
            else: ready_since=None
            time.sleep(0.05)
        return False

    def stop_child(self):
        worker=self.worker
        self.worker=None
        if worker is None or worker.poll() is not None: return
        try:
            worker.send_signal(signal.SIGINT)
            worker.wait(timeout=10)
        except subprocess.TimeoutExpired:
            worker.kill()
            worker.wait()
        except ProcessLookupError:
            worker.wait()

    def prune(self,state):
        keep={state["active"],state.get("previous")}
        if self.control.releases.exists():
            for release in self.control.releases.iterdir():
                if SHA.fullmatch(release.name) and release.name not in keep and release.is_dir() and not release.is_symlink():
                    try: shutil.rmtree(release)
                    except OSError: print("이전 릴리스 정리 실패",flush=True)

    def expire(self):
        state=self.control.load()
        if state.get("previous") and time.time()>=state.get("rollback_until",0) and not state.get("pending"):
            state.update(previous=None,rollback_until=0)
            self.control.save(state)
            self.prune(state)

    def process_request(self):
        req=self.control.claim()
        if req is None: return
        state=self.control.load()
        old=state["active"]
        switched=False
        try:
            if req["kind"]=="update":
                target=self.repo.latest()
                if target==old:
                    self.control.finish(state,req,True,"이미 최신 버전입니다.")
                    return
                self.repo.require_forward(old,target)
                print(f"업데이트 검증 중: {target[:7]}",flush=True)
                self.prepare(target)
            else:
                target=rollback_target(state,time.time())
                self.check_release(target)
            if self.stopping: raise UpdateError("런처 종료 요청")
            target_version=self.repo.version(target)
            old_version=self.repo.version(old)
            self.stop_child()
            switched=True
            copy_db(self.db,self.backup)
            state["pending"].update(phase="trial",target=target,backup=True)
            self.control.save(state)
            self.start_child(target)
            if not self.wait_ready(): raise UpdateError("새 실행 버전이 정상 연결되지 않았습니다.")
            if req["kind"]=="update":
                state.update(active=target,previous=old,rollback_until=time.time()+ROLLBACK_SECONDS)
                message=f"업데이트 완료: {old_version} → {target_version} · 24시간 이내 /롤백 가능"
            else:
                state.update(active=target,previous=None,rollback_until=0)
                message=f"롤백 완료: {old_version} → {target_version}"
            self.control.finish(state,req,True,message)
        except (Exception,KeyboardInterrupt) as exc:
            # State stays on the previous committed active release until readiness is verified.
            message=str(exc) if isinstance(exc,UpdateError) else type(exc).__name__
            if switched:
                self.stop_child()
                state=self.control.load()
                if (state.get("pending") or {}).get("backup"):
                    # If the trial failed before ready, restore the pre-trial snapshot.
                    copy_db(self.backup,self.db)
                if not self.stopping: self.start_child(old)
            state=self.control.load()
            self.control.finish(state,req,False,f"작업 실패 · 이전 버전 유지: {message}")
            print(f"업데이트/롤백 실패: {message}",flush=True)
            if not self.stopping and switched and not self.wait_ready():
                raise UpdateError("이전 버전의 재시작도 실패했습니다.")
        else:
            print(message,flush=True)
            self.prune(state)

    def run(self):
        self.initialize()
        try:
            self.start_child(self.control.load()["active"])
            if not self.wait_ready():
                if self.stopping: return
                raise UpdateError("봇 시작 실패: 토큰, 인터넷 및 콘솔을 확인하세요.")
            while not self.stopping:
                if self.worker.poll() is not None:
                    raise UpdateError("봇 프로세스가 종료되었습니다.")
                if self.control.request.exists():
                    request=read_json(self.control.request)
                    if request and time.time()>=request.get("queued_at",0)+2:
                        self.process_request()
                self.expire()
                time.sleep(0.5)
        finally:
            self.stop_child()

def main():
    root=Path(__file__).resolve().parent
    env=read_config(root)
    if not env.get("DISCORD_TOKEN"):
        raise UpdateError("설치 폴더의 .env에 DISCORD_TOKEN을 설정하세요.")
    supervisor=Supervisor(root,env)
    # Lock released automatically when this launcher process exits.
    with (supervisor.control.directory/"launcher.lock").open("a") as lock:
        try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: raise UpdateError("이미 실행 중인 도빵선생 런처가 있습니다.") from None
        def stop(signum,frame): supervisor.stopping=True
        signal.signal(signal.SIGINT,stop); signal.signal(signal.SIGTERM,stop)
        supervisor.run()

if __name__=="__main__":
    try: main()
    except UpdateError as exc:
        print(str(exc),file=sys.stderr,flush=True)
        raise SystemExit(1)
