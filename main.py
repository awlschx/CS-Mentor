"""CS-Mentor 本地开发一键启动入口（支持在 PyCharm 中直接点击绿色运行按钮启动前后端一体服务）."""

import shutil
import subprocess
import sys
from pathlib import Path

import uvicorn

_ROOT_DIR = Path(__file__).resolve().parent
_FRONTEND_DIR = _ROOT_DIR / "frontend"
_FRONTEND_INDEX = _FRONTEND_DIR / "dist" / "index.html"


def _ensure_frontend_dist() -> None:
    """若 frontend/dist 尚未构建且本机安装了 npm，启动前自动执行一次前端打包."""
    if _FRONTEND_INDEX.is_file() or not (_FRONTEND_DIR / "package.json").is_file():
        return
    npm_bin = shutil.which("npm.cmd" if sys.platform == "win32" else "npm")
    if not npm_bin:
        return
    print("  [Frontend] 检测到 frontend/dist 尚未构建，正在自动编译前端静态包...")
    if not (_FRONTEND_DIR / "node_modules").is_dir():
        subprocess.run([npm_bin, "install", "--no-audit", "--no-fund"], cwd=_FRONTEND_DIR, check=True)
    subprocess.run([npm_bin, "run", "build"], cwd=_FRONTEND_DIR, check=True)


if __name__ == "__main__":
    _ensure_frontend_dist()
    print("=" * 64)
    print("  CS-Mentor 服务启动中（FastAPI 已直接托管 React 前端静态包）...")
    print("  -> React 学习工作台 : http://127.0.0.1:8000")
    print("  -> 可视化流式调试台 : http://127.0.0.1:8000/playground")
    print("  -> Swagger 接口文档 : http://127.0.0.1:8000/docs")
    print("=" * 64)
    loop_factory = "asyncio:SelectorEventLoop" if sys.platform == "win32" else "auto"
    uvicorn.run("app.main:app", host="127.0.0.1", port=8000, reload=True, loop=loop_factory)
