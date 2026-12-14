"""交互工作台。只读本机已核公开资料分区及数值计算，不接受路径、脚本、设备或写工程请求。"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock
import json
import math
from pathlib import Path
import secrets
import shutil
import time
import urllib.parse

import design_studies
import engineering_iteration
import reference_index as shelf


def calculate(data):
    if not isinstance(data,dict) or set(data)-{"model","inputs","previous","input_kind"}:
        raise ValueError("只接受验算模型、数值参数与上次工作点")
    kind=data.get("input_kind","example")
    if kind not in ("example","provided"):
        raise ValueError("必须区分教学示例和本人核实的参数")
    key=data.get("model")
    if not isinstance(key,str) or key not in design_studies.STUDIES:
        raise ValueError("无效的计算主题")
    def recalculate(inputs):
        if not isinstance(inputs,dict) or any(type(x) not in (float,int) or not math.isfinite(x)
                                              for x in inputs.values()):
            raise ValueError("参数必须是有界数值")
        if set(inputs)!=set(design_studies.STUDIES[key]["fields"]):
            raise ValueError("当前工作台必须使用完整字段，不自动补入默认值")
        outcome=design_studies.run(key,inputs,example=kind=="example")
        if outcome["missing"]:
            raise ValueError("请补全 "+"、".join(outcome["missing"].values()))
        return outcome
    result=recalculate(data["inputs"])
    previous=data.get("previous")
    changes=engineering_iteration.delta(recalculate(previous),result) if previous is not None else None
    return {"calculation":result,"change":changes,"scope":"工作态单点重算，未执行现场或正式签核"}


def question_hits(server, query):
    """Read only verified core passages. Never return a local path or run OCR."""
    import knowledge
    import engineering_work
    import semantic_library
    import task_sources
    text=task_sources._query_text(query,())
    if (not text.strip() or not semantic_library.automatic_allowed(
            text, standards=task_sources._standard_requests(text), min_chars=3)):
        raise ValueError("请用“找原文”核对具体料号、文件名或标准版次。")
    try:
        book=engineering_work.Library(server.root)
        result=semantic_library.search(book,text,limit=4)
    except (ImportError,RuntimeError,ValueError,OSError,AttributeError,KeyError,TypeError) as exc:
        raise ValueError("本地语义索引未就绪。可继续按关键词找原文。") from exc
    if result["status"]=="exact_required":
        raise ValueError("请用“找原文”核对具体料号、厂家或标准版次。")
    if result["status"] in ("not_installed","verification_gap"):
        raise ValueError("原件或索引需要重新核对。请先按关键词找原文。")
    hits=[]
    base=(server.root/shelf.STORE.parent).resolve()
    for row in result["results"]:
        doc=book.documents[row["id"]]
        path=knowledge.library_path(book.root,doc["source_file"])
        href=None
        page=row["position"]
        if isinstance(page,int) and path.suffix.lower()==".pdf" and path.is_relative_to(base):
            key="document/"+row["sha256"]
            server.attachments[key]=(path.relative_to(base).as_posix(),row["sha256"])
            href=key+"#page="+str(page)
        hits.append({"name":row["title"],"location":f"PDF 第 {page} 页" if isinstance(page,int) else page,
                     "origin":row["retrieval"],"excerpt":row.get("excerpt",""),"href":href})
    return {"hits":hits,"scope":"本机语义线索，须核原页和工况。"}


class LocalServer(ThreadingHTTPServer):
    allow_reuse_address=False
    daemon_threads=True
    request_queue_size=8

    def __init__(self,root,html,allowed,timeout=1800):
        super().__init__(("127.0.0.1",0),Session)
        self.timeout=1
        self.deadline_seconds=timeout
        self.token=secrets.token_urlsafe(24)
        self.host_port=f"127.0.0.1:{self.server_port}"
        self.origin="http://"+self.host_port
        self.prefix="/"+self.token+"/"
        self.page=self.origin+self.prefix
        self.document=html.encode("utf-8")
        self.root=Path(root).resolve()
        self.attachments=dict(allowed)
        self.lock=Lock()
        self.last_used=time.monotonic()
        self.end_requested=False

    def serve_session(self):
        try:
            while not self.end_requested and time.monotonic()-self.last_used<self.deadline_seconds:
                self.handle_request()
        finally:
            self.server_close()


class Session(BaseHTTPRequestHandler):
    server_version="EngineeringWorkbench"
    sys_version=""

    def log_message(self,*args):
        # 无访问日志，不写查询参数、随机访问路径或资料名称。
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(6)

    def reply(self,status,content,kind="application/json; charset=utf-8"):
        content=content if isinstance(content,bytes) else json.dumps(content,ensure_ascii=False,allow_nan=False).encode()
        self.send_response(status)
        self.send_header("Content-Type",kind)
        self.send_header("Content-Length",str(len(content)))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("X-Frame-Options","DENY")
        self.send_header("Referrer-Policy","no-referrer")
        self.end_headers()
        self.wfile.write(content)

    def valid(self):
        return (self.client_address[0]=="127.0.0.1" and self.headers.get_all("Host")==[self.server.host_port]
                and self.path.startswith(self.server.prefix) and "?" not in self.path)

    def do_GET(self):
        if not self.valid():
            self.reply(404,{"error":"无此会话"})
            return
        endpoint=self.path[len(self.server.prefix):]
        if not endpoint:
            self.server.last_used=time.monotonic()
            self.reply(200,self.server.document,"text/html; charset=utf-8")
            return
        with self.server.lock:
            allowed=self.server.attachments.get(endpoint)
        if not allowed:
            self.reply(404,{"error":"附件未登记"})
            return
        asset,sha=allowed
        try:
            source=shelf.resolve_attachment(self.server.root/shelf.STORE,asset,sha)
            if source.suffix.lower()!=".pdf":
                raise ValueError("只提供 PDF")
        except (ValueError,OSError):
            self.reply(409,{"error":"原件缺失或发生变更"})
            return
        self.server.last_used=time.monotonic()
        self.send_response(200)
        self.send_header("Content-Type","application/pdf")
        self.send_header("Cache-Control","no-store")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Content-Length",str(source.stat().st_size))
        self.end_headers()
        try:
            with source.open("rb") as stream:
                shutil.copyfileobj(stream,self.wfile,length=256*1024)
        except (BrokenPipeError,ConnectionResetError,TimeoutError):
            pass

    def do_POST(self):
        if (not self.valid() or self.headers.get_all("Origin")!=[self.server.origin]
                or self.headers.get_content_type()!="application/json" or "Transfer-Encoding" in self.headers):
            self.reply(403,{"error":"只接受本次工作台的本机请求"})
            return
        endpoint=self.path[len(self.server.prefix):]
        try:
            size=int(self.headers.get("Content-Length","0"))
            if not 1<=size<=16000:
                raise ValueError("请求大小不符合要求")
            data=json.loads(self.rfile.read(size).decode("utf-8"))
            if not isinstance(data,dict):
                raise ValueError("请提供结构化输入")
            self.server.last_used=time.monotonic()
            if endpoint=="calculate":
                self.reply(200,calculate(data))
            elif endpoint in {"search","question"}:
                query=data.get("terms")
                if set(data)!={"terms"} or not isinstance(query,str) or not query.strip() or len(query)>128:
                    raise ValueError("填写 1 到 128 个字符的关键词")
                with self.server.lock:
                    if endpoint=="question":
                        self.reply(200,question_hits(self.server,query))
                        return
                    path=self.server.root/shelf.STORE
                    if not path.is_file():
                        raise ValueError("此安装未附加个人资料架")
                    rows=shelf.lookup(path,query.split(),limit=6,verify=True,published_only=True,include_curated=True)
                    clean=[]
                    for row in rows:
                        href=None
                        if row.get("asset","").lower().endswith(".pdf"):
                            key="document/"+row["sha256"]
                            self.server.attachments[key]=(row["asset"],row["sha256"])
                            href=key+"#page="+row["location"].removeprefix("PDF ")
                        clean.append({**{k:row[k] for k in ("name","location","origin","excerpt","sha256")},"href":href})
                self.reply(200,{"hits":clean,"scope":"仅本机书籍、手册、标准和厂商设计资料"})
            elif endpoint=="stop" and data=={}:
                # Return the acknowledgement before the main loop closes the
                # loopback socket and its process can exit with daemon workers.
                try:
                    self.reply(200,{"closed":True})
                    self.wfile.flush()
                finally:
                    self.server.end_requested=True
            else:
                self.reply(404,{"error":"无此操作"})
        except (ValueError,ArithmeticError,TypeError,KeyError,RecursionError) as exc:
            self.reply(400,{"error":str(exc)[:150]})
        except (OSError,shelf.sqlite3.Error):
            self.reply(409,{"error":"资料索引不可用，请从命令行核对状态"})


def prepare(root,content,timeout=1800):
    attachments={}
    for t in content["topics"].values():
        for source in t["pages"]+t["refs"]:
            existing=source.get("link")
            if not existing:
                continue
            raw=urllib.parse.unquote(existing.split("#")[0])
            path=(root/raw).resolve()
            sha=source.get("sha256")
            if not sha or not path.is_relative_to((root/shelf.STORE.parent).resolve()) or path.suffix.lower()!=".pdf":
                source["link"]=None
                continue
            key="document/"+sha
            attachments[key]=(path.relative_to(root/shelf.STORE.parent).as_posix(),sha)
            source["link"]=key+"#page="+str(source.get("position") or source.get("page"))
    content["interactive"]=True
    content["semanticAvailable"]=(root/shelf.STORE.parent/"semantic/ready.json").is_file()
    import workbench
    return LocalServer(root,workbench.html(content),attachments,timeout=timeout)
