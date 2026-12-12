"""调用超时：把「超时」从一句设计变成真实可触发的执行路径。

为什么需要这一层：
ToolSpec.timeout 和配置里的 TOOL_CALL_TIMEOUT 原本都存在，但没有任何东西
去「计时」——工具自己抛 TimeoutError 才会进 except 分支，而真实的 HTTP/SDK
调用并不会主动抛。于是「不确定态反查」那套代码本质上是死代码。

实现取舍（必须说清）：
- 工具体当前是同步的（本地 SQL / SDK），不是 async，所以无法用 anyio.fail_after。
- 这里用单工作线程 + future.result(timeout)：主线程阻塞等待，工作线程独占执行，
  两者不会并发访问同一个 Session。
- 已知局限：超时后工作线程无法被强制终止，它会跑完（结果被丢弃）。
  对「写操作」这意味着副作用可能仍然发生——这恰好是不确定态反查存在的原因，
  不是这里应该掩盖的问题。
- 真实生产里的正确形态是把外部调用改成 async HTTP 客户端，用 fail_after 取消；
  本地 SQL 工具本身毫秒级，不需要线程隔离。
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, TypeVar

T = TypeVar("T")


def call_with_timeout(fn: Callable[..., T], timeout: float, *args: Any, **kwargs: Any) -> T:
    """在限定时间内执行同步函数，超时抛 TimeoutError。

    timeout <= 0 视为不限制（便于测试或本地调试关闭该保护）。
    """
    if not timeout or timeout <= 0:
        return fn(*args, **kwargs)

    pool = ThreadPoolExecutor(max_workers=1)
    try:
        future = pool.submit(fn, *args, **kwargs)
        try:
            return future.result(timeout=timeout)
        except TimeoutError:
            # 不等待工作线程结束（wait=False）——否则超时形同虚设，
            # 因为退出时会阻塞到那个慢调用跑完。
            # 不取消也不代表成功：写操作可能在超时后仍然落库，
            # 上层必须走 lookup_by_receipt 反查，而不是假设失败。
            raise TimeoutError(f"工具调用超过 {timeout}s 未返回") from None
    finally:
        pool.shutdown(wait=False)