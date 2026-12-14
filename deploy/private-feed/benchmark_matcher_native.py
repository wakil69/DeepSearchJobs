"""Temporary native Mac ARM benchmark. Inputs are wholly fictional."""
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time
from urllib.request import Request, urlopen

stage = Path(sys.argv[1]).resolve()
cli = Path(sys.argv[2]).resolve()
with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
base = f"http://127.0.0.1:{port}"
(STAGE_HOME := stage / "home").mkdir(exist_ok=True)
model_store = stage / "model-store"
model_store.mkdir(exist_ok=True)
env = {"HOME": str(STAGE_HOME), "TMPDIR": str(stage), "PATH": "/usr/bin:/bin",
       "OLLAMA_NO_CLOUD":"1","OLLAMA_HOST":f"127.0.0.1:{port}",
       "OLLAMA_MODELS":str(model_store),"OLLAMA_NUM_PARALLEL":"1",
       "OLLAMA_MAX_LOADED_MODELS":"1","OLLAMA_CONTEXT_LENGTH":"2048"}
fixture = stage / "Modelfile"
fixture.write_text("FROM " + str(stage / "qwen.gguf") + "\nPARAMETER num_ctx 2048\n"
                   "PARAMETER num_gpu 0\nPARAMETER num_thread 1\nPARAMETER temperature 0\n")
with (stage / "runner.log").open("w") as log:
    p = subprocess.Popen(["/usr/bin/nice","-n","10",str(cli),"serve"],
                         env=env,cwd=stage,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
    try:
        for _ in range(50):
            try:
                with urlopen(base + "/api/version", timeout=1) as r:
                    print("Native server", json.load(r)["version"], flush=True)
                break
            except OSError:
                if p.poll() is not None:
                    raise RuntimeError("Native Ollama server exited")
                time.sleep(0.3)
        else:
            raise RuntimeError("Native loopback server did not start")
        subprocess.run([str(cli),"create","rm-qwen-probe","-f",str(fixture)],env=env,cwd=stage,check=True,timeout=120)
        messages=[
            {"role":"system","content":"Extract skills in the given job text. Copy the three technology names exactly. Output only JSON with a skills array and do not add skills."},
            {"role":"user","content":"Fictional Bengaluru testing role. Required: Python, PostgreSQL, and pytest. Good documentation also matters."}
        ]
        body=json.dumps({"model":"rm-qwen-probe","messages":messages,
             "format":{"type":"object","properties":{"skills":{"type":"array","items":{"type":"string"}}},"required":["skills"]},
             "stream":False,"keep_alive":"2m",
             "options":{"temperature":0,"num_ctx":2048,"num_predict":100,"num_thread":1,"num_gpu":0}}).encode()
        for kind in ("cold","warm"):
            t=time.monotonic()
            req=Request(base+"/api/chat",data=body,headers={"Content-Type":"application/json"})
            with urlopen(req,timeout=60) as response:
                out=json.load(response)
            skills=json.loads(out["message"]["content"])["skills"]
            actual=sorted(s.casefold() for s in skills)
            wall=round(time.monotonic()-t,2)
            print(kind,{"seconds":wall,"prompt_tokens":out["prompt_eval_count"],"output_tokens":out["eval_count"],
                        "tokens_per_second":round(out["eval_count"]/(out["eval_duration"]/1e9),2),
                        "exact_skills":actual==["postgresql","pytest","python"]},flush=True)
            if actual!=["postgresql","pytest","python"]: raise AssertionError("Model did not return exact fixture skills")
        with urlopen(base+"/api/ps",timeout=5) as r:
            info=json.load(r)["models"][0]
            print({"model_size":info.get("size"),"vram_bytes":info.get("size_vram"),"context":info.get("context_length")},flush=True)
            assert info.get("size_vram")==0
        rss = subprocess.run(["/bin/ps","-o","pid,ppid,rss","-p",str(p.pid)],capture_output=True,text=True,check=True)
        print("Server RSS (KiB; inference child not included):",rss.stdout.strip().splitlines()[-1].split()[-1])
    finally:
        try: os.killpg(p.pid,signal.SIGTERM)
        except ProcessLookupError: pass
        try: p.wait(5)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid,signal.SIGKILL)
            p.wait()
