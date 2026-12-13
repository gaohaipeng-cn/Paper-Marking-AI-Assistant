# -*- coding: utf-8 -*-
"""扫描仪（WIA）调用：不依赖第三方驱动，直接用系统 WIA 组件弹出扫描界面。"""
import subprocess
import tempfile
from pathlib import Path
from typing import List

SCRIPT = r"""
[Console]::OutputEncoding=[System.Text.Encoding]::UTF8
$ErrorActionPreference='Stop'
$dir = '__DIR__'
try {
  $cd = New-Object -ComObject WIA.CommonDialog
  $img = $cd.ShowAcquireImage(1,1,0,"{B96B3CAF-0728-11D3-9D7B-0000F81EF32E}",$false,$true,$false)
  if ($null -eq $img) { Write-Output 'ERR:未取得扫描图像'; exit 2 }
  $path = Join-Path $dir ('scan_' + (Get-Date -Format 'HHmmss_fff') + '.png')
  $img.SaveFile($path)
  Write-Output $path
} catch {
  Write-Output ('ERR:' + $_.Exception.Message)
  exit 1
}
"""


def scan_one_page(out_dir) -> List[str]:
    """调用系统 WIA 扫描一张，返回生成的图片路径；失败抛出中文异常。"""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    script = SCRIPT.replace("__DIR__", str(out).replace("'", "''"))
    with tempfile.NamedTemporaryFile("w", suffix=".ps1", delete=False, encoding="utf-8-sig") as f:
        f.write(script)
        script_path = f.name
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-File", script_path],
            capture_output=True, text=True, timeout=180,
            encoding="utf-8", errors="replace")
    finally:
        try:
            Path(script_path).unlink()
        except Exception:
            pass
    lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
    ok = [ln for ln in lines if not ln.startswith("ERR:")]
    if ok:
        return ok
    msg = "；".join(ln[4:] for ln in lines if ln.startswith("ERR:")) or (proc.stderr or "").strip()[:200]
    raise RuntimeError(msg or "未检测到可用的扫描仪，或扫描被取消")
