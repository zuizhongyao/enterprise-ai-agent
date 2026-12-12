"""阶段四：工程化加固测试 —— 认证、审批、参数校验、异常处理、日志。"""
import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.core.security import verify_token, check_approval
from backend.config import settings

client = TestClient(app)


class TestSecurity:
    @pytest.mark.asyncio
    async def test_01_auth_disabled_by_default(self):
        """默认关闭认证，verify_token 直接放行。"""
        original = settings.ENABLE_AUTH
        settings.ENABLE_AUTH = False
        try:
            await verify_token(x_api_token=None)
        finally:
            settings.ENABLE_AUTH = original

    @pytest.mark.asyncio
    async def test_02_auth_enabled_rejects_bad_token(self):
        from fastapi import HTTPException
        original = settings.ENABLE_AUTH
        settings.ENABLE_AUTH = True
        try:
            with pytest.raises(HTTPException) as e:
                await verify_token(x_api_token="wrong-token")
            assert e.value.status_code == 401
        finally:
            settings.ENABLE_AUTH = original

    @pytest.mark.asyncio
    async def test_03_auth_enabled_accepts_valid_token(self):
        original = settings.ENABLE_AUTH
        settings.ENABLE_AUTH = True
        try:
            await verify_token(x_api_token=settings.API_TOKEN)
        finally:
            settings.ENABLE_AUTH = original

    def test_04_approval_non_strict_allows(self):
        """非严格审批模式：记录但放行。"""
        assert check_approval("create_exception_ticket", "ORD-TEST", strict=False) is True

    def test_05_approval_disabled_allows(self):
        original = settings.REQUIRE_APPROVAL
        settings.REQUIRE_APPROVAL = False
        try:
            assert check_approval("any_op", "x", strict=True) is True
        finally:
            settings.REQUIRE_APPROVAL = original


class TestValidationAndErrors:
    def test_06_validation_error_format(self):
        """参数校验失败返回统一格式（422 + success=false + errors）。"""
        # analyze 的 save_report 传非法布尔值
        r = client.post("/api/finance/analyze", params={"save_report": "not-a-bool"})
        assert r.status_code == 422
        body = r.json()
        assert body["success"] is False and "errors" in body

    def test_07_report_not_found(self):
        r = client.get("/api/reports/999999")
        assert r.status_code == 200
        assert r.json()["success"] is False
        assert "不存在" in r.json()["message"]

    def test_08_process_time_header(self):
        """响应包含处理耗时头（可观测性）。"""
        r = client.get("/api/health")
        assert "x-process-time-ms" in r.headers

    def test_09_no_stack_trace_leak(self):
        """404 不泄露堆栈。"""
        r = client.get("/api/nonexistent")
        assert r.status_code == 404
        assert "traceback" not in r.text.lower()

    def test_10_log_file_created(self):
        """日志系统已写入文件。"""
        from pathlib import Path
        log_file = Path(settings.LOG_DIR) / "app.log"
        # 触发一次请求产生日志
        client.get("/api/health")
        assert log_file.exists(), f"日志文件未创建: {log_file}"
