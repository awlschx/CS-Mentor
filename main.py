"""CS-Mentor 本地开发一键启动入口（支持在 PyCharm 中直接点击绿色运行按钮启动）."""

import uvicorn

if __name__ == "__main__":
    print("=" * 62)
    print("  CS-Mentor Phase 1 服务启动中...")
    print("  -> 可视化流式调试台 : http://127.0.0.1:8000/playground")
    print("  -> Swagger 接口文档 : http://127.0.0.1:8000/docs")
    print("=" * 62)
    uvicorn.run("app.main:app", host="127.0.0.1", port=8000, reload=True)
