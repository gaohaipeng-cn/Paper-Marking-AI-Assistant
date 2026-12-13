# -*- coding: utf-8 -*-
"""手机无线拍照：一次性局域网临时 HTTP 服务（带随机 token，软件关闭即销毁）。"""
import socket
import threading
import time
import uuid
from pathlib import Path
from typing import List

from flask import Flask, Response, request

PAGE = """<!doctype html>
<html lang="zh-CN"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<title>纸笔阅卷AI分析助手 · 手机拍照上传</title>
<style>
*{box-sizing:border-box}
body{margin:0;background:#0f172a;color:#e2e8f0;font-family:-apple-system,"Microsoft YaHei",sans-serif}
header{padding:14px 16px;background:#1e293b;position:sticky;top:0;z-index:9;box-shadow:0 2px 10px #0006}
h1{font-size:16px;margin:0 0 4px}
.sub{font-size:12px;color:#94a3b8}
.wrap{padding:16px}
.hero{background:#1e293b;border:1px solid #334155;border-radius:14px;padding:18px;text-align:center;margin-bottom:14px}
.hero .icon{font-size:38px;line-height:1.2}
.hero p{font-size:13px;color:#94a3b8;margin:8px 0 0;line-height:1.6}
button{width:100%;border:0;border-radius:12px;padding:17px;font-size:17px;font-weight:600;color:#fff;background:#2563eb;margin-top:12px}
button.ghost{background:#334155}
button:active{opacity:.75}
.tip{font-size:12px;color:#94a3b8;margin-top:14px;line-height:1.7}
.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin-top:16px}
.grid img{width:100%;border-radius:8px;aspect-ratio:3/4;object-fit:cover;border:1px solid #334155}
.badge{display:inline-block;background:#16a34a;padding:2px 8px;border-radius:99px;font-size:12px;margin-left:6px}
.foot{text-align:center;font-size:11px;color:#64748b;padding:18px 0 24px}
#count{font-size:14px;color:#38bdf8;margin-top:14px;text-align:center}
</style></head>
<body>
<header>
  <h1>纸笔阅卷AI分析助手 · 手机拍照 <span class="badge">已连接</span></h1>
  <div class="sub">点下方按钮会打开手机系统相机，拍完即自动上传</div>
</header>
<div class="wrap">
  <div class="hero">
    <div class="icon">📷</div>
    <p>为避免浏览器在局域网 HTTP 页面禁用摄像头，这里直接调用手机自带相机拍摄，成功率和清晰度都更高。</p>
  </div>
  <button id="shot">拍摄上传（调用系统相机）</button>
  <button class="ghost" id="pick">从相册选择</button>
  <div id="count">已上传 0 面</div>
  <div class="grid" id="grid"></div>
  <div class="tip">提示：试卷平铺在桌面、光线均匀，镜头正对试卷，避免阴影和反光；每次拍一整面，拍完在电脑端统一切分；请按“一名学生全部面 → 下一名学生”的顺序连续拍摄。</div>
</div>
<div class="foot">数据仅在教师本机局域网内传输，不上传互联网</div>
<input type="file" id="camera" accept="image/*" capture="environment" style="display:none">
<input type="file" id="album" accept="image/*" multiple style="display:none">
<script>
const TOKEN = "__TOKEN__";
const grid = document.getElementById('grid');
let n = 0;
const queue = [];
let uploading = false;
function upload(blob){
  const fd = new FormData();
  fd.append('file', blob, 'phone_'+Date.now()+'.jpg');
  fetch('/upload?token='+encodeURIComponent(TOKEN), {method:'POST', body:fd})
    .then(r=>r.json()).then(j=>{
      if(j.ok){ n++; document.getElementById('count').textContent='已上传 '+n+' 面'+(queue.length?' · 待上传 '+queue.length+' 面':'');
        const im=document.createElement('img'); im.src=j.thumb||''; grid.prepend(im);
      } else { alert('上传失败：'+(j.error||'未知错误')); }
      uploading=false; pump();
    }).catch(()=>{ alert('网络异常，请确认与电脑在同一 Wi-Fi'); uploading=false; pump(); });
}
function pump(){
  if(uploading || !queue.length) return;
  uploading=true;
  upload(queue.shift());
}
function enqueue(files){
  files.forEach(f=>{
    if(f.size>15*1024*1024){ alert('图片超过 15MB，请降低拍摄分辨率或压缩后再传'); return; }
    queue.push(f);
  });
  document.getElementById('count').textContent='已上传 '+n+' 面'+(queue.length?' · 待上传 '+queue.length+' 面':'');
  pump();
}
function sendFiles(input){
  enqueue([...input.files]);
  input.value='';
}
document.getElementById('shot').onclick=()=>document.getElementById('camera').click();
document.getElementById('pick').onclick=()=>document.getElementById('album').click();
document.getElementById('camera').onchange=e=>sendFiles(e.target);
document.getElementById('album').onchange=e=>sendFiles(e.target);
</script></body></html>"""


def local_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        try:
            return socket.gethostbyname(socket.gethostname())
        except Exception:
            return "127.0.0.1"


class PhoneCaptureServer:
    """启动/停止一次性拍照服务，收到的图片进入 received 列表供界面轮询。"""

    def __init__(self, save_dir: Path):
        self.save_dir = Path(save_dir)
        self.save_dir.mkdir(parents=True, exist_ok=True)
        self.token = uuid.uuid4().hex
        self.port = 0
        self.url = ""
        self.received: List[str] = []
        self._server = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def start(self, port: int = 0) -> str:
        self.stop()
        app = Flask("phone_capture")
        app.config["MAX_CONTENT_LENGTH"] = 20 * 1024 * 1024
        app.logger.disabled = True

        @app.route("/")
        def index():
            if request.args.get("token") != self.token:
                return Response("校验失败：请重新扫描电脑上的二维码", status=403)
            return PAGE.replace("__TOKEN__", self.token)

        @app.route("/upload", methods=["POST"])
        def upload():
            if request.args.get("token") != self.token:
                return {"ok": False, "error": "校验失败"}, 403
            f = request.files.get("file")
            if not f:
                return {"ok": False, "error": "没有收到图片"}, 400
            ext = Path(f.filename or "p.jpg").suffix.lower()
            if ext not in (".jpg", ".jpeg", ".png", ".webp"):
                ext = ".jpg"
            out = self.save_dir / f"phone_{time.strftime('%H%M%S')}_{uuid.uuid4().hex[:6]}{ext}"
            f.save(str(out))
            thumb = self._thumb(out)
            with self._lock:
                self.received.append(str(out))
            return {"ok": True, "thumb": thumb}

        from werkzeug.serving import make_server
        self._server = make_server("0.0.0.0", port, app, threaded=True)
        self.port = self._server.server_port
        self.url = f"http://{local_ip()}:{self.port}/?token={self.token}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self.url

    def _thumb(self, path: Path) -> str:
        """返回缩略图的 data URI，手机端立即显示预览。"""
        try:
            import base64
            from .imageio_utils import imread, imwrite, resize_max
            img = imread(path)
            if img is None:
                return ""
            img = resize_max(img, 200)
            p = path.with_name(path.stem + "_thumb.jpg")
            if not imwrite(p, img):
                return ""
            b64 = base64.b64encode(p.read_bytes()).decode("ascii")
            return f"data:image/jpeg;base64,{b64}"
        except Exception:
            return ""

    def pop_received(self) -> List[str]:
        with self._lock:
            items = list(self.received)
            self.received.clear()
        return items

    def stop(self) -> None:
        if self._server is not None:
            try:
                self._server.shutdown()
            except Exception:
                pass
            self._server = None
        self._thread = None
        self.url = ""
