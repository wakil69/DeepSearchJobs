import asyncio
import importlib.util
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time
from urllib.request import urlopen

stage = Path(sys.argv[1]).resolve()
upstream = Path(sys.argv[2]).resolve()
overlay = Path(sys.argv[3]).resolve()
with socket.socket() as sock:
    sock.bind(("127.0.0.1",0))
    port = sock.getsockname()[1]
appenv = {"HOME":str(stage/"home"),"TMPDIR":str(stage),"PATH":"/usr/bin:/bin",
          "OLLAMA_MODELS":str(stage/"model-store"),
          "OLLAMA_HOST":f"127.0.0.1:{port}","OLLAMA_NO_CLOUD":"1",
          "OLLAMA_NUM_PARALLEL":"1","OLLAMA_MAX_LOADED_MODELS":"1"}
if os.environ.get("RM_PARSER_CHILD") != "1":
    p = subprocess.Popen(["/usr/bin/nice","-n","10",str(stage/"runtime"/"ollama"),"serve"],
                         env=appenv,cwd=stage,stdout=(stage/"parser_engine.log").open("w"),
                         stderr=subprocess.STDOUT,start_new_session=True)
    try:
        for _ in range(60):
            try:
                with urlopen(f"http://127.0.0.1:{port}/api/tags",timeout=1) as r:
                    assert any(x["model"]=="rm-qwen-probe:latest" for x in json.load(r)["models"])
                break
            except OSError:
                if p.poll() is not None: raise RuntimeError("Portable server did not start")
                time.sleep(0.25)
        else: raise RuntimeError("Portable server did not respond")
        env = {"PATH":"/usr/bin:/bin","HOME":str(stage/"home"),"TMPDIR":str(stage),
               "RM_PARSER_CHILD":"1","RM_FIXTURE_OLLAMA_PORT":str(port),
               "DATA_DIR":str(stage/"upstream-fixture-data"),"MATCHER_LOCAL_MODEL":"rm-qwen-probe",
               "PYTHONDONTWRITEBYTECODE":"1"}
        result=subprocess.run([str(upstream/".venv"/"bin"/"python"),__file__,str(stage),str(upstream),str(overlay)],
                              env=env,cwd=stage,timeout=180)
        try:
            with urlopen(f"http://127.0.0.1:{port}/api/ps",timeout=4) as r:
                loaded=json.load(r)["models"]
                print("Inference runtime",[(m.get("context_length"),m.get("size"),m.get("size_vram")) for m in loaded],flush=True)
        except OSError: pass
        raise SystemExit(result.returncode)
    finally:
        try: os.killpg(p.pid,signal.SIGTERM)
        except ProcessLookupError: pass
        try: p.wait(5)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid,signal.SIGKILL)
            p.wait()

sys.path.insert(0,str(upstream))
spec=importlib.util.spec_from_file_location("app.llm",overlay)
mod=importlib.util.module_from_spec(spec)
sys.modules["app.llm"]=mod
spec.loader.exec_module(mod)
mod.HOST,mod.PORT="127.0.0.1",int(os.environ["RM_FIXTURE_OLLAMA_PORT"])
from app.services.parser import parse_resume_to_json
from app.services.improver import extract_job_keywords

doc="""# Pat Example
Bengaluru

## Experience
Software Engineer, Fictional Lab (Jan 2023 - Dec 2025)
- Wrote Python APIs and PostgreSQL queries.
- Tested releases with pytest.

## Education
B.Tech, Fictional College
"""
jd="Fictional Bengaluru testing role. Required: Python, PostgreSQL, and pytest. Good written communication."
async def check():
    start=time.monotonic()
    parsed=await asyncio.wait_for(parse_resume_to_json(doc),timeout=120)
    print("Resume schema validated; seconds",round(time.monotonic()-start,2),flush=True)
    raw=json.dumps(parsed,ensure_ascii=True)
    signals={word:word.casefold() in raw.casefold() for word in ("Pat Example","Fictional Lab","Software Engineer","Fictional College","Python","PostgreSQL","pytest")}
    print("Fixture evidence retained:",signals,flush=True)
    assert all(signals.values()), signals
    start=time.monotonic()
    extracted=await asyncio.wait_for(extract_job_keywords(jd),timeout=60)
    keywords=json.dumps(extracted,ensure_ascii=True).casefold()
    assert all(k in keywords for k in ("python","postgresql","pytest")), sorted(extracted)
    print("Matcher real keyword extractor retained required test skills; seconds",round(time.monotonic()-start,2),flush=True)
asyncio.run(check())
