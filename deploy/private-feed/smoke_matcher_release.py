"""Disposable real-worker staging client: fixed fictional tokens and data only."""
from http.client import HTTPConnection
from pathlib import Path
import re
from secrets import token_hex
from threading import Thread
from time import monotonic, sleep, time
from urllib.parse import urlencode

from matcher_adapter import ResumeMatcher
from matcher_google import GoogleBoundary
from matcher_listings import Listing, RoleSearch
from matcher_portal import Portal
from matcher_queue import MatchQueue
from matcher_workflow import MatcherWorkflow

CLIENT="fixture.apps.googleusercontent.com"
TOKENS={1:"aaa.bbb.ccc",2:"ddd.eee.fff"}
ACCOUNTS={f"fictional{i}@example.test":slot for i,slot in enumerate(("matcher-one","matcher-two"),1)}

def verify(token, audience):
    owner=next(n for n,t in TOKENS.items() if token==t)
    return {"iss":"https://accounts.google.com","sub":f"fixture-{owner}","aud":CLIENT,
            "iat":int(time())-1,"exp":int(time())+600,
            "email":f"fictional{owner}@example.test","email_verified":True}

def listing(selection):
    assert isinstance(selection,RoleSearch) and selection.role=="Backend Engineer"
    return Listing("Backend Engineer","Fictional Hiring Lab",
                "Fictional Bengaluru software engineering role. Essential: Python, PostgreSQL, pytest. Nice to have: Kubernetes and Terraform.",
                "https://example.test/fictional-role")

root=Path("/state")
boundary=GoogleBoundary(audience=CLIENT,allowed=ACCOUNTS,pins=root/"staging-pins",
                         session_secret=b"s"*32,verify=verify)
boundary.init_pins()
flow=MatcherWorkflow(MatchQueue(root/"staging-queue",ttl=1800),ResumeMatcher,listing,ttl=1200)
flow.start()
portal=Portal(("127.0.0.1",0),boundary,flow,b"p"*32)
thread=Thread(target=portal.serve_forever,daemon=True)
thread.start()

def req(path, owner, method="GET", body=None, ctype=None):
    conn=HTTPConnection(*portal.server_address,timeout=12)
    headers={"Authorization":"Bearer "+TOKENS[owner]} if owner else {}
    if ctype:
        headers["Content-Type"]=ctype
    try:
        conn.request(method,path,body=body,headers=headers)
        response=conn.getresponse()
        assert response.getheader("Cache-Control")=="private, no-store"
        return response.status,response.getheader("Location"),response.read()
    finally:
        conn.close()

def submit(owner):
    status,_,html=req("/match",owner)
    assert status==200 and b"Find a job and prepare a draft" in html
    csrf,=re.findall(b'name="csrf" value="([^"]+)"',html)
    fields={"csrf":csrf,"role":b"Backend Engineer","experience":b"mid","document":Path(f"/fixture/resume{owner}.docx").read_bytes()}
    boundary=token_hex(16)
    body=[]
    for name,val in fields.items():
        suffix='; filename="fixture.docx"' if name=="document" else ""
        body.extend([f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"{suffix}\r\n\r\n'.encode(),val,b"\r\n"])
    body.append(f"--{boundary}--\r\n".encode())
    status,url,_=req("/match/start",owner,"POST",b"".join(body),"multipart/form-data; boundary="+boundary)
    assert status==303,f"Upload could not queue: {status}"
    return url

def await_state(path,owner,marker,secs):
    end=monotonic()+secs
    while monotonic()<end:
        status,_,html=req(path,owner)
        if status!=200 or b"finish this draft" in html:
            raise AssertionError("Draft did not finish")
        if marker in html:
            return html
        sleep(4)
    raise TimeoutError("Staging step reached deadline")

def post(path,owner,url,csrf):
    return req(path,owner,"POST",urlencode({"draft":url.split("=")[1],"csrf":csrf.decode()}),"application/x-www-form-urlencoded")[0]

assert req("/match",None)[0]==403
one=submit(1)
two=submit(2)
print("Both isolated fixture accounts queued without opening any listing",flush=True)
for owner,path,other in ((1,one,two),(2,two,one)):
    assert req(other,owner)[0]==404
    assert req(other.replace("/draft","/pdf"),owner)[0]==404
for owner,path,other in ((1,one,two),(2,two,one)):
    html=await_state(path,owner,b"Review your tailored draft",540)
    owner_name=("Pat Example", "Sam Sample")[owner-1]
    assert owner_name.encode() in html
    assert all(x in html for x in (b"Fictional Lab",b"Python",b"PostgreSQL",b"pytest"))
    # Check displayed resume review, not any source job description.
    assert b"Kubernetes" not in html and b"Terraform" not in html
    approve,erase=re.findall(b'name="csrf" value="([^"]+)"',html)
    assert post("/match/approve",owner,other,approve)==404
    assert post("/match/approve",owner,path,approve)==303
    await_state(path,owner,b"Your draft is approved",380)
    status,_,pdf=req(path.replace("/draft","/pdf"),owner)
    assert status==200 and pdf.startswith(b"%PDF-1.4") and owner_name.encode().hex().encode() in pdf
    assert post("/match/erase",owner,path,erase)==200
    assert req(path,owner)[0]==404
    print(f"Account {owner}: actual review, approval, PDF, and deletion passed",flush=True)
print("PASS private ARM automatic draft to PDF, two tenants; Google authorization simulated",flush=True)
