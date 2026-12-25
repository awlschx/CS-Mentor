"""命令行一键初始化 CS 核心知识树与精选知识库文档."""

import asyncio

from app.core.database import AsyncSessionLocal, engine
from app.services.seed_service import SeedService


async def main() -> None:
    try:
        async with AsyncSessionLocal() as session:
            summary = await SeedService(session).seed_all(force_reindex=False)
            print("CS-Mentor 种子知识库初始化完成:")
            print(f"  - 新增知识点节点 : {summary.nodes_created}")
            print(f"  - 新增前置依赖边 : {summary.edges_created}")
            print(f"  - 新入库文档数量 : {summary.documents_ingested}")
            print(f"  - 总计知识切片数 : {summary.total_chunks}")
            print(f"  - 向量计算模式   : {summary.embedding_mode}")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
