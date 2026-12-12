"""财务域模型。"""
from datetime import date, datetime
from sqlalchemy import String, Float, Date, DateTime, Integer
from sqlalchemy.orm import Mapped, mapped_column
from ..database import Base


class FinanceRecord(Base):
    __tablename__ = "finance_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(100), nullable=False)
    amount: Mapped[float] = mapped_column(Float, nullable=False)
    type: Mapped[str] = mapped_column(String(20), nullable=False, comment="income / expense")
    currency: Mapped[str] = mapped_column(String(10), default="CNY")
    description: Mapped[str] = mapped_column(String(255), default="")
    source_file: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
