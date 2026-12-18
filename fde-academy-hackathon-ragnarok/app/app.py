"""RAGnarök governed claims assistant — FastAPI entry point.

Run from the repository folder:

    python app/app.py

The contract is POST /ask.  A small browser client at GET / adds typed questions
and, where the browser supports it, voice input/output through the Web Speech
API.  No model API key is needed: verified rule and database answers are
composed deterministically, so arithmetic is never delegated to a language
model.
"""
from __future__ import annotations

import logging
import os
import sys
import time
from pathlib import Path

# Read app/.env if it exists. Environment variables already set by the host win.
_ENV = Path(__file__).resolve().parent / ".env"
if _ENV.exists():
    for _line in _ENV.read_text(encoding="utf-8-sig").splitlines():
        _key, _eq, _val = _line.strip().partition("=")
        if _eq and not _key.startswith("#") and _val.strip():
            os.environ.setdefault(_key.strip(), _val.strip())

_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

from fastapi import FastAPI  # noqa: E402
from fastapi.responses import HTMLResponse  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

from ragnarok.assistant import Assistant  # noqa: E402

LOG = logging.getLogger("ragnarok")


def data_dir() -> Path:
    configured = os.environ.get("DATA_DIR")
    if configured:
        return Path(configured).expanduser().resolve()
    return (_THIS_DIR.parent / "data").resolve()


class User(BaseModel):
    id: str
    role: str


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    user: User
    conversation_id: str | None = None


app = FastAPI(
    title="RAGnarök — LaneSure governed claims assistant",
    description=(
        "Deterministic money rules, read-only role-filtered database tools, authority-aware evidence "
        "and hard refusal/privacy guards. POST /ask follows hackathon/API.md."
    ),
    version="1.0.0",
)
_assistant: Assistant | None = None


def get_assistant() -> Assistant:
    global _assistant
    if _assistant is None:
        _assistant = Assistant(data_dir())
    return _assistant


@app.on_event("startup")
def warm_up() -> None:
    """Load the data room before the first request so answer latency stays low."""
    get_assistant()


@app.get("/health")
def health() -> dict:
    assistant = get_assistant()
    return {
        "status": "ok",
        "data_dir": str(assistant.data_dir),
        "retrieval": bool(assistant.retrieval),
        "scenario_date": "2026-12-18",
        "media_cache_records": len(assistant.room.media),
    }


@app.post("/ask")
def ask(req: AskRequest) -> dict:
    started = time.perf_counter()
    try:
        response = get_assistant().answer(
            req.question, {"id": req.user.id, "role": req.user.role}, req.conversation_id
        )
    except Exception:  # noqa: BLE001 - a failed request must not expose internals or crash the desk
        LOG.exception("ask failed")
        response = {
            "answer": "I couldn't complete that request because of a service error. Please try again.",
            "value": None,
            "sources": [],
            "refused": False,
        }
    LOG.info(
        "ask role=%s conv=%s refused=%s ms=%d",
        req.user.role, bool(req.conversation_id), response.get("refused"), int((time.perf_counter() - started) * 1000),
    )
    return response


_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>RAGnarök · LaneSure Claims Desk</title>
<style>
:root{color-scheme:dark;--bg:#0c111b;--panel:#151d2c;--line:#2b3850;--ink:#edf2fb;--mut:#9fb0c9;--acc:#41d6b2;--warn:#ffb86b}
*{box-sizing:border-box}body{margin:0;font:16px/1.5 system-ui,Segoe UI,sans-serif;background:radial-gradient(circle at 15% 0,#172743,#0c111b 50%);color:var(--ink)}
main{max-width:930px;margin:0 auto;padding:34px 20px 60px}h1{margin:0 0 4px;font-size:2rem;letter-spacing:-.03em}
.tag{color:var(--acc);font-weight:700;font-size:.8rem;letter-spacing:.12em;text-transform:uppercase}.sub{color:var(--mut);margin:0 0 24px}
.card{background:linear-gradient(180deg,#182235,#131b29);border:1px solid var(--line);border-radius:18px;padding:20px;box-shadow:0 16px 55px #0007}
.row{display:flex;gap:12px;flex-wrap:wrap}.row>*{flex:1;min-width:150px}label{display:block;color:var(--mut);font-size:.8rem;margin:0 0 5px}
input,select,textarea{width:100%;background:#0c1320;color:var(--ink);border:1px solid var(--line);border-radius:10px;padding:10px 12px;font:inherit}
textarea{min-height:105px;resize:vertical}button{cursor:pointer;border:0;border-radius:10px;padding:12px 18px;font:inherit;font-weight:700;background:var(--acc);color:#06241c}
button.ghost{background:#203149;color:var(--ink);border:1px solid var(--line)}button:disabled{opacity:.55;cursor:wait}
.actions{display:flex;gap:10px;flex-wrap:wrap;margin-top:14px;align-items:center}.hint{font-size:.8rem;color:var(--mut)}
#out{margin-top:20px;display:none}.badge{display:inline-block;border-radius:99px;padding:3px 10px;font-size:.78rem;font-weight:700;background:#153a34;color:var(--acc)}
.refused{background:#422f1e;color:var(--warn)}#answer{font-size:1.16rem;line-height:1.65;margin:14px 0;white-space:pre-wrap}
.meta{border-top:1px solid var(--line);margin-top:14px;padding-top:12px;color:var(--mut);font-size:.88rem}.pill{background:#0d1727;border:1px solid var(--line);border-radius:8px;padding:5px 9px;display:inline-block;margin:3px 5px 0 0;word-break:break-word}
code{color:var(--acc)} .dot{width:7px;height:7px;border-radius:50%;background:var(--acc);display:inline-block;margin-right:7px}
</style></head><body><main>
<div class="tag">FDE Academy Hackathon · RAGnarök</div><h1>LaneSure Claims Desk</h1>
<p class="sub"><span class="dot"></span>Verified evidence, deterministic money rules, and a read-only claims database. Ask in plain words{voice_note}.</p>
<section class="card">
<div class="row"><div><label for="uid">Your ID</label><input id="uid" value="ST-003" autocomplete="off"></div>
<div><label for="role">Role</label><select id="role"><option value="claims_executive">Claims executive</option><option value="claims_manager">Claims manager</option><option value="customer">Customer</option></select></div>
<div><label for="conv">Conversation ID</label><input id="conv" value="demo-1" autocomplete="off"></div></div>
<div style="margin-top:12px"><label for="q">Question</label><textarea id="q" placeholder="e.g. Work out the payable amount on claim CL-26-0004802 under the policy terms."></textarea></div>
<div class="actions"><button id="send">Get verified answer</button><button id="mic" class="ghost" type="button">🎙 Ask by voice</button>
<label class="hint" style="flex:0;min-width:0;margin:0"><input type="checkbox" id="speak" checked style="width:auto;padding:0"> Read answer aloud</label></div>
<div id="status" class="hint" style="margin-top:10px">Supplied synthetic data · scenario date 18 December 2026 · no answer is a promise of payment.</div>
</section>
<section id="out" class="card"><span id="badge" class="badge">Answered from verified evidence</span><div id="answer"></div><div id="value" class="meta"></div><div id="sources" class="meta"></div></section>
<script>
const $=id=>document.getElementById(id);let recognition=null;
function setStatus(t){$('status').textContent=t}
async function ask(){
  const question=$('q').value.trim();if(!question){setStatus('Type or say a question first.');return}
  $('send').disabled=true;setStatus('Checking evidence and rules…');
  try{
    const r=await fetch('/ask',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({question,user:{id:$('uid').value.trim(),role:$('role').value},conversation_id:$('conv').value.trim()||null})});
    if(!r.ok)throw Error('HTTP '+r.status);const d=await r.json();
    $('out').style.display='block';$('badge').textContent=d.refused?'Declined':'Answered from verified evidence';$('badge').className='badge'+(d.refused?' refused':'');
    $('answer').textContent=d.answer||'';$('value').textContent=d.value===null||d.value===undefined?'':('Short answer: '+d.value);
    const box=$('sources');box.textContent='';const lab=document.createElement('div');lab.textContent='Sources';box.appendChild(lab);
    (d.sources||[]).forEach(s=>{const x=document.createElement('span');x.className='pill';x.textContent=s;box.appendChild(x)});
    setStatus('Done.');if($('speak').checked&&'speechSynthesis' in window){speechSynthesis.cancel();speechSynthesis.speak(new SpeechSynthesisUtterance(d.answer||''))}
  }catch(e){setStatus('Request failed: '+e.message)}finally{$('send').disabled=false}
}
$('send').onclick=ask;$('q').addEventListener('keydown',e=>{if((e.ctrlKey||e.metaKey)&&e.key==='Enter')ask()});
$('mic').onclick=()=>{
  const SR=window.SpeechRecognition||window.webkitSpeechRecognition;
  if(!SR){setStatus('Voice input is not supported in this browser. Chrome or Edge supports it; typed questions still work.');return}
  if(recognition){recognition.stop();recognition=null;$('mic').textContent='🎙 Ask by voice';return}
  recognition=new SR();recognition.lang='en-IN';recognition.interimResults=false;recognition.onresult=e=>{$('q').value=e.results[0][0].transcript;recognition=null;$('mic').textContent='🎙 Ask by voice';ask()};
  recognition.onerror=e=>{setStatus('Voice input error: '+e.error);recognition=null;$('mic').textContent='🎙 Ask by voice'};recognition.onend=()=>{if(recognition){recognition=null;$('mic').textContent='🎙 Ask by voice'}};
  $('mic').textContent='■ Stop listening';setStatus('Listening…');recognition.start();
};
</script></main></body></html>"""


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return _PAGE.format(voice_note=", by voice")


if __name__ == "__main__":
    import uvicorn

    logging.basicConfig(level=logging.INFO)
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))
