"""经营规程服务：阈值的唯一读取入口。

为什么要这一层：
BusinessPolicy 表建了但没人消费，阈值仍散落在决策器的 if 里——
表是摆设，改阈值仍要改代码、提测、发版。

这一层把「阈值从哪来」收口成一个可替换的接口：
- 决策器不再写 `days >= 5`，而是 `policy.get_int("logistics.severe_delay_days", 5)`；
- 表里改了值，下一次决策立即生效，无需重启；
- 表里没有该键时回落到默认值，保证空库也能跑（演示/测试友好）。

缺口要诚实说明：逐请求读库意味着每个任务多一次 SELECT。
真实系统的做法是「本地缓存 + 失效通知」（配置中心推送），这里不做，
因为单机演示场景下一次索引查询的代价远低于引入缓存的复杂度。
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from ..models import BusinessPolicy


class PolicyService:
    def __init__(self, db: Session):
        self.db = db

    def _raw(self, key: str) -> BusinessPolicy | None:
        return (
            self.db.query(BusinessPolicy)
            .filter(BusinessPolicy.key == key)
            .first()
        )

    def get_str(self, key: str, default: str = "") -> str:
        row = self._raw(key)
        if row is None or row.value == "":
            return default
        return row.value

    def get_int(self, key: str, default: int = 0) -> int:
        """取整数阈值。库里存了脏数据时回落默认值，不抛异常——
        阈值读不出来不该让整个决策链路失败。"""
        raw = self._raw(key)
        if raw is None:
            return default
        try:
            return int(float(raw.value))
        except (TypeError, ValueError):
            return default

    def get_float(self, key: str, default: float = 0.0) -> float:
        raw = self._raw(key)
        if raw is None:
            return default
        try:
            return float(raw.value)
        except (TypeError, ValueError):
            return default

    def get_bool(self, key: str, default: bool = False) -> bool:
        raw = self._raw(key)
        if raw is None:
            return default
        return str(raw.value).strip().lower() in ("1", "true", "yes", "on")

    def snapshot(self, category: str = "") -> dict[str, str]:
        """一次取一批阈值，用于把「当前判定口径」写进证据，让决策可追溯。"""
        q = self.db.query(BusinessPolicy)
        if category:
            q = q.filter(BusinessPolicy.category == category)
        return {r.key: r.value for r in q.all()}