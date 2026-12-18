import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from launcher import Supervisor
from maplebot.update_control import Control, initial_state, write_json, UpdateError
A="a"*40
B="b"*40

class Repo:
    def latest(self): return B
    def require_forward(self,active,target): pass
    def version(self,sha): return {A:"1.2.0",B:"1.2.1"}[sha]

class SupervisorTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.db=self.root/"data.db"
        with sqlite3.connect(self.db) as db:
            db.execute("create table test(value text)"); db.execute("insert into test values('original')")
        self.c=Control(self.root/".updates")
        self.c.save(initial_state(A))
        self.s=Supervisor(self.root,{"MAPLEBOT_DB":str(self.db)},repo=Repo(),ready_timeout=1,settle=0.05)
        self.addCleanup(self.s.stop_child)
        self.release(A)
        self.s.start_child(A)
        self.assertTrue(self.s.wait_ready())
    def release(self,sha,fail=False):
        release=self.c.release(sha)
        (release/"maplebot").mkdir(parents=True)
        (release/"maplebot/__init__.py").touch()
        (release/"VERSION").write_text("1.2.0" if sha==A else "1.2.1")
        code="""import os, json, time, pathlib, sqlite3, signal, sys
signal.signal(signal.SIGINT, lambda *args: sys.exit(0))
if BAD:
    with sqlite3.connect(os.environ['MAPLEBOT_DB']) as db: db.execute("update test set value='bad'")
    raise SystemExit(2)
root=pathlib.Path(os.environ['MAPLEBOT_UPDATE_ROOT'])
temp=root/'ready.tmp'
temp.write_text(json.dumps({'boot':os.environ['MAPLEBOT_BOOT_ID']}))
temp.replace(root/'ready.json')
while True:
    time.sleep(0.1)
"""
        (release/"maplebot/bot.py").write_text("BAD="+str(fail)+"\n"+code)
        if sha!=A:
            py=release/".venv/bin/python"; py.parent.mkdir(parents=True)
            py.symlink_to(sys.executable)
        write_json(release/".prepared.json",{"sha":sha})
    def queue(self,kind):
        self.c.queue(kind,5,5,time.time()-5)
        self.s.process_request()
    def test_update_and_manual_rollback_keep_latest_db(self):
        self.release(B)
        self.queue("update")
        state=self.c.load()
        self.assertEqual(state["active"],B)
        self.assertEqual(state["previous"],A)
        self.assertAlmostEqual(state["rollback_until"]-time.time(),86400,delta=3)
        with sqlite3.connect(self.db) as db: db.execute("update test set value='after-update'")
        self.queue("rollback")
        state=self.c.load()
        self.assertEqual(state["active"],A)
        self.assertIsNone(state["previous"])
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute("select value from test").fetchone(),("after-update",))
    def test_failed_trial_restores_previous_version_and_db(self):
        self.release(B,fail=True)
        self.queue("update")
        state=self.c.load()
        self.assertEqual(state["active"],A)
        self.assertFalse(state["result"]["success"])
        self.assertTrue(self.s.wait_ready())
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute("select value from test").fetchone(),("original",))
    def test_interrupted_trial_recovery(self):
        self.s.stop_child()
        from maplebot.update_control import copy_db
        copy_db(self.db,self.s.backup)
        with sqlite3.connect(self.db) as db: db.execute("update test set value='partial'")
        self.c.queue("update",5,5)
        self.c.claim()
        state=self.c.load(); state["pending"]["phase"]="trial"; state["pending"]["backup"]=True
        self.c.save(state)
        self.s.initialize()
        self.assertEqual(self.c.load()["active"],A)
        self.assertIsNone(self.c.load()["pending"])
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute("select value from test").fetchone(),("original",))
    def test_same_version_does_not_restart(self):
        self.release(B); self.queue("update")
        pid=self.s.worker.pid
        self.queue("update")
        self.assertEqual(self.s.worker.pid,pid)
        self.assertEqual(self.c.load()["previous"],A)

    def test_preparation_failure_keeps_existing_process(self):
        pid=self.s.worker.pid
        def fail(sha): raise UpdateError("validation failed")
        self.s.prepare=fail
        self.queue("update")
        self.assertEqual(self.s.worker.pid,pid)
        self.assertEqual(self.c.load()["active"],A)
        self.assertFalse(self.c.load()["result"]["success"])

    @unittest.skipUnless(sys.platform.startswith("linux"),"Linux launcher")
    def test_worker_exits_if_launcher_is_killed(self):
        import signal
        import subprocess
        self.s.stop_child()
        script="""import sys,time,pathlib,os
from launcher import Supervisor
class Repo:
    def version(self,sha): return '1.2.0'
root=pathlib.Path(sys.argv[1])
supervisor=Supervisor(root,{'MAPLEBOT_DB':str(root/'data.db')},repo=Repo())
supervisor.start_child('a'*40)
(root/'worker.pid').write_text(str(supervisor.worker.pid))
while True: time.sleep(0.1)
"""
        parent=subprocess.Popen([sys.executable,"-c",script,str(self.root)],stdout=subprocess.DEVNULL)
        pid=None
        try:
            deadline=time.monotonic()+3
            while not (self.root/"worker.pid").exists() and time.monotonic()<deadline:
                time.sleep(0.05)
            pid=int((self.root/"worker.pid").read_text())
            parent.kill(); parent.wait(timeout=3)
            def live():
                stat=Path(f"/proc/{pid}/stat")
                try: return stat.read_text().rsplit(")",1)[1].split()[0]!="Z"
                except FileNotFoundError: return False
            deadline=time.monotonic()+1
            while live() and time.monotonic()<deadline: time.sleep(0.05)
            self.assertFalse(live(),"worker survived its launcher's death")
        finally:
            if parent.poll() is None: parent.kill(); parent.wait()
            if pid:
                try: os.kill(pid,signal.SIGTERM)
                except ProcessLookupError: pass
