"""财务服务：Excel 解析、数据清洗、指标计算。业务计算全部由 Python 完成。"""
from datetime import date
from io import BytesIO
from typing import Any

import pandas as pd
from sqlalchemy import case, func
from sqlalchemy.orm import Session

from ..models import FinanceRecord
from ..schemas.business import FinanceMetrics


class FinanceService:
    def __init__(self, db: Session):
        self.db = db

    # ---------- 数据访问 ----------
    def list_records(
        self, start_date: date | None = None, end_date: date | None = None, limit: int = 1000
    ) -> list[FinanceRecord]:
        q = self.db.query(FinanceRecord)
        if start_date:
            q = q.filter(FinanceRecord.date >= start_date)
        if end_date:
            q = q.filter(FinanceRecord.date <= end_date)
        return q.order_by(FinanceRecord.date.desc()).limit(limit).all()

    def add_records(self, records: list[dict[str, Any]], source_file: str = "") -> int:
        """批量写入清洗后的财务记录。"""
        objs = [FinanceRecord(source_file=source_file, **r) for r in records]
        self.db.add_all(objs)
        self.db.commit()
        return len(objs)

    # ---------- 业务计算（确定性，非 AI） ----------
    def calculate_metrics(self, records: list[FinanceRecord]) -> FinanceMetrics:
        """按 type 聚合收入/支出/利润。金额精度保留 2 位。"""
        revenue = round(sum(r.amount for r in records if r.type == "income"), 2)
        expense = round(sum(r.amount for r in records if r.type == "expense"), 2)
        return FinanceMetrics(
            revenue=revenue,
            expense=expense,
            profit=round(revenue - expense, 2),
            record_count=len(records),
        )

    def category_breakdown(self, records: list[FinanceRecord]) -> dict[str, float]:
        """按类别汇总金额。"""
        breakdown: dict[str, float] = {}
        for r in records:
            breakdown[r.category] = round(breakdown.get(r.category, 0.0) + r.amount, 2)
        return breakdown

    def monthly_trend(self) -> list[dict[str, Any]]:
        """按月统计收入与支出趋势。"""
        # 用 SQLAlchemy case() 标准表达式，SQLite / PostgreSQL 均兼容
        month_expr = func.to_char(FinanceRecord.date, "YYYY-MM")
        if self.db.bind.dialect.name == "sqlite":
            month_expr = func.strftime("%Y-%m", FinanceRecord.date)

        rows = (
            self.db.query(
                month_expr.label("month"),
                func.sum(
                    case((FinanceRecord.type == "income", FinanceRecord.amount), else_=0)
                ).label("revenue"),
                func.sum(
                    case((FinanceRecord.type == "expense", FinanceRecord.amount), else_=0)
                ).label("expense"),
            )
            .group_by("month")
            .order_by("month")
            .all()
        )
        return [
            {"month": r.month, "revenue": round(r.revenue or 0, 2), "expense": round(r.expense or 0, 2)}
            for r in rows
        ]

    # ---------- Excel 解析与清洗 ----------
    @staticmethod
    def parse_excel(file_bytes: bytes) -> tuple[list[dict[str, Any]], list[str]]:
        """解析 Excel，返回 (清洗后的记录, 错误列表)。

        期望列：date, category, amount, type（income/expense），可选 description。
        清洗规则：去空行、金额转数值、日期标准化、type 归一化、丢弃非法行。
        """
        errors: list[str] = []
        try:
            df = pd.read_excel(BytesIO(file_bytes), engine="openpyxl")
        except Exception as exc:  # noqa: BLE001
            return [], [f"Excel 读取失败: {exc}"]

        required = {"date", "category", "amount", "type"}
        missing = required - set(df.columns)
        if missing:
            return [], [f"缺少必需列: {', '.join(sorted(missing))}"]

        records: list[dict[str, Any]] = []
        for idx, row in df.iterrows():
            try:
                raw_type = str(row["type"]).strip().lower()
                # 中英文类型归一化
                if raw_type in ("income", "收入", "in", "收"):
                    rtype = "income"
                elif raw_type in ("expense", "支出", "成本", "out", "支"):
                    rtype = "expense"
                else:
                    raise ValueError(f"未知类型: {row['type']}")

                amount = float(row["amount"])
                parsed_date = pd.to_datetime(row["date"]).date()

                records.append(
                    {
                        "date": parsed_date,
                        "category": str(row["category"]).strip(),
                        "amount": round(amount, 2),
                        "type": rtype,
                        "description": str(row.get("description", "") or ""),
                    }
                )
            except Exception as exc:  # noqa: BLE001
                errors.append(f"第 {idx + 2} 行跳过: {exc}")
        return records, errors
