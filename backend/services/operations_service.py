"""运营服务：任务统计、完成率计算、延期识别（纯规则）。"""
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from ..models import Employee, Task
from ..schemas.business import DepartmentStats


class OperationsService:
    def __init__(self, db: Session):
        self.db = db

    def list_tasks(self, department: str | None = None) -> list[Task]:
        q = self.db.query(Task).join(Employee)
        if department:
            q = q.filter(Employee.department == department)
        return q.all()

    def _is_overdue(self, task: Task, now: datetime) -> bool:
        return (
            task.status != "completed"
            and task.deadline is not None
            and task.deadline < now
        )

    def calculate_completion_rate(self, tasks: list[Task]) -> float:
        if not tasks:
            return 0.0
        completed = sum(1 for t in tasks if t.status == "completed")
        return round(completed / len(tasks) * 100, 2)

    def get_overdue_tasks(self, tasks: list[Task], now: datetime | None = None) -> list[Task]:
        now = now or datetime.now()
        return [t for t in tasks if self._is_overdue(t, now)]

    def department_stats(self, now: datetime | None = None) -> list[DepartmentStats]:
        """按部门汇总任务完成率与延期数。"""
        now = now or datetime.now()
        employees = self.db.query(Employee).all()
        dept_map: dict[str, list[Task]] = {}
        for emp in employees:
            dept_map.setdefault(emp.department, []).extend(emp.tasks)

        stats: list[DepartmentStats] = []
        for dept, tasks in dept_map.items():
            completed = sum(1 for t in tasks if t.status == "completed")
            overdue = len(self.get_overdue_tasks(tasks, now))
            stats.append(
                DepartmentStats(
                    department=dept,
                    total=len(tasks),
                    completed=completed,
                    overdue=overdue,
                    completion_rate=self.calculate_completion_rate(tasks),
                )
            )
        return sorted(stats, key=lambda s: s.completion_rate)

    def overall_summary(self, now: datetime | None = None) -> dict[str, Any]:
        tasks = self.list_tasks()
        now = now or datetime.now()
        completed = sum(1 for t in tasks if t.status == "completed")
        overdue = len(self.get_overdue_tasks(tasks, now))
        return {
            "total_tasks": len(tasks),
            "completed_tasks": completed,
            "overdue_tasks": overdue,
            "completion_rate": self.calculate_completion_rate(tasks),
        }
