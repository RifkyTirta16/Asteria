"""Optional Linux fallback using Ollama's bundled llama-server on a private Unix socket."""

from contextlib import contextmanager
from hashlib import file_digest
from pathlib import Path
import re
import subprocess
import tempfile
import time

import httpx

from custom.research import m11_local as local


def weights(client, model):
    if model not in local.MODELS:
        raise ValueError("Unsupported model")
    show = client.post("/api/show",json={"model":model}).raise_for_status().json()
    match = re.search(r"^FROM [^\n]+/sha256-([a-f0-9]{64})$",show["modelfile"],re.M)
    if not match:
        raise ValueError("Expected a local model digest")
    digest = match[1]
    path = Path.home()/".ollama"/"models"/"blobs"/("sha256-"+digest)
    with path.open("rb") as blob:
        if file_digest(blob,"sha256").hexdigest()!=digest:
            raise ValueError("Local text weights differ from Ollama")
    return path


@contextmanager
def server(path,model):
    root = Path("/usr/local/lib/ollama")
    opts = local.OPTIONS
    with tempfile.TemporaryDirectory(prefix="m11-") as directory:
        sock = str(Path(directory)/"model.sock")
        args = [str(root/"llama-server"),"--offline","--host",sock,"--no-ui","--no-agent",
                "--model",str(path),"--alias",model,"--load-mode","mmap","--no-repack",
                "--no-warmup","--parallel","1","--ctx-size",str(opts["num_ctx"]),
                "--threads",str(opts["num_thread"]),"--batch-size","128","--reasoning","off"]
        proc = subprocess.Popen(args,cwd=directory,env={"LD_LIBRARY_PATH":str(root),"HOME":directory,
            "PATH":"/usr/bin:/bin"},stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            with httpx.Client(base_url="http://localhost",transport=httpx.HTTPTransport(uds=sock),
                              trust_env=False,timeout=local.TIMEOUT) as client:
                limit = time.monotonic() + 180
                while time.monotonic() < limit:
                    if proc.poll() is not None:
                        raise RuntimeError("Local GGUF process exited before becoming ready")
                    try:
                        if client.get("/health", timeout=2).status_code == 200:
                            break
                    except httpx.TransportError:
                        time.sleep(0.3)
                        continue
                    time.sleep(0.3)
                else:
                    raise TimeoutError("GGUF process did not start")
                yield client
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


def review(client, model, features):
    base = local.request_body(model,features)
    body = {"model":model,"messages":base["messages"],"stream":False,"max_tokens":local.OPTIONS["num_predict"],
            "temperature":local.OPTIONS["temperature"],"seed":local.OPTIONS["seed"],
            "response_format":{"type":"json_schema","json_schema":{"name":"review","strict":True,"schema":local.FORMAT}}}
    start=time.monotonic()
    try:
        data=local.read_json(client.post("/v1/chat/completions",json=body).raise_for_status().text)
        choice, = data["choices"]
        result=local.parse_response({"model":data["model"],"done":True,"done_reason":choice["finish_reason"],
                                     "message":choice["message"],"error":data.get("error")},model)
    except httpx.TimeoutException:
        result={"error":"timeout"}
    except httpx.HTTPError:
        result={"error":"unavailable"}
    except (KeyError, ValueError, TypeError, AttributeError):
        result={"error":"invalid_response"}
    seconds=round(time.monotonic()-start,3)
    if seconds >= local.TIMEOUT:
        result={"error":"timeout"}
    return {"seconds":seconds,"answer":result}


def collect(model,signals,out):
    path=out/local.filename(model)
    if path.exists() or not 1 <= len(signals) <= 48:
        raise ValueError("Use a fresh folder and 1 to 48 signals")
    with local.session(model) as (ollama,digest,version):
        blob=weights(ollama,model)
        start=time.monotonic()
        with server(blob,model) as client:
            record={"model":model,"digest":digest,"ollama":version,"protocol":local.protocol(),
                    "signals":local.fingerprint(signals),"votes":[], "text_gguf":blob.name[7:],
                    "load_seconds":round(time.monotonic()-start,3)}
            print(model,"GGUF ready",record["load_seconds"],flush=True)
            for i, item in enumerate(signals,1):
                vote=review(client,model,item["features"])
                record["votes"].append({"id":item["id"],**vote})
                local.validate(record,model,signals)
                local.save(path,record)
                print(model,f"{i}/{len(signals)}",vote["seconds"],vote["answer"].get("error","ok"),flush=True)
                if "error" in vote["answer"]:
                    return False
    return True
