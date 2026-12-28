import asyncio
import sys

if sys.platform == "win32":
    # psycopg 的异步连接需要使用 SelectorEventLoop。
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
