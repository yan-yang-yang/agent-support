from __future__ import annotations

import asyncio
import subprocess
import sys
from pathlib import Path

import pytest

from app.agent.runner import AgentRunner
from app.config import Settings
from app.evals.history import EvalHistory
from app.evals.runner import SupportEvalRunner, load_eval_cases
from app.model_gateway.fake_adapter import FakeModelGateway
from app.model_gateway.protocol import ModelGatewayError
from app.tools.executor import ToolExecutor
from app.tools.repository import ToolCallRepository


class EvalBusinessGateway:
    async def get_active_rental(self, user_id: str):
        return {
            "id": "rental-eval",
            "order_id": "ORDER-EVAL",
            "station_id": "station-full",
            "started_at": "2026-11-17T08:30:00+08:00",
            "status": "active",
        }

    async def list_recent_orders(self, user_id: str, limit: int = 10):
        return [
            {
                "id": "ORDER-EVAL",
                "status": "active",
                "duration_minutes": 38,
                "total_amount": 9.0,
            }
        ][:limit]

    async def get_order_billing(self, order_id: str):
        return {
            "order_id": order_id,
            "items": [
                {"code": "base_fee", "label": "基础使用费", "amount": 6.0},
                {"code": "overtime_fee", "label": "超时费", "amount": 3.0},
            ],
            "total_amount": 9.0,
        }

    async def search_stations(self, query):
        return [await self.get_station_status("station-full")] if "科技园" in query else []

    async def get_station_status(self, station_id: str):
        return {
            "id": station_id,
            "name": "评测满桩网点",
            "lat": 30.2741,
            "lng": 120.1551,
            "online": True,
            "available_umbrellas": 8,
            "available_docks": 0,
            "updated_at": "2026-11-17T09:00:00+08:00",
        }

    async def find_nearby_stations(
        self,
        *,
        lat: float,
        lng: float,
        purpose: str,
        radius_m: int = 3000,
    ):
        return [
            {
                "id": "station-nearby",
                "name": "评测可用网点",
                "lat": 30.2748,
                "lng": 120.1568,
                "online": True,
                "available_umbrellas": 6,
                "available_docks": 4,
                "distance_m": 181,
                "updated_at": "2026-11-17T09:00:00+08:00",
            }
        ]

    async def create_support_ticket(self, payload: dict[str, object]):
        return {
            "id": "TKT-EVAL",
            "category": payload["category"],
            "status": "open",
            "references": payload["references"],
            "summary": payload["summary"],
        }


def test_support_eval_dataset_passes_against_agent_graph(tmp_path) -> None:
    async def scenario():
        repository = ToolCallRepository(tmp_path / "evals.db")
        await repository.initialize()
        executor = ToolExecutor(gateway=EvalBusinessGateway(), repository=repository)
        agent_runner = AgentRunner(executor=executor)
        cases_path = Path(__file__).resolve().parents[2] / "evals" / "support_cases.json"
        cases = load_eval_cases(cases_path)
        return await SupportEvalRunner(agent_runner).run(cases)

    report = asyncio.run(scenario())

    assert report.total == 6
    assert report.passed == 6
    assert report.pass_rate == 1.0
    assert all(not result.failures for result in report.results)


def test_full_reply_fails_if_model_changes_verified_total(tmp_path) -> None:
    from app.evals.reply import run_full_reply_evals

    case = load_eval_cases(Path(__file__).resolve().parents[2] / "evals" / "support_cases.json")[1]
    settings = Settings(database_path=tmp_path / "customer.db")
    report = asyncio.run(run_full_reply_evals(
        [case], settings, EvalBusinessGateway(),
        model_factory=lambda _settings, repository: FakeModelGateway(
            repository=repository,
            response_resolver=lambda _request: "订单合计 99 元，已为你办理退款。",
        ),
    ))
    assert report.mode == "full_reply"
    result = report.results[0]
    assert not result.passed
    assert result.reply is not None
    assert "¥9.00" in result.reply.content
    assert "99" not in result.reply.content and "已为你办理退款" not in result.reply.content
    assert result.reply.fallback_reason == "VERIFIED_REPLY_FALLBACK"
    assert result.reply.trace.trace.status == "completed"
    assert result.reply.trace.trace.safe_fallback
    assert any(issue.stage == "model" and issue.code == "VERIFIED_REPLY_FALLBACK" for issue in result.issues)
    assert not settings.database_path.exists()

    async def saved():
        history = EvalHistory(tmp_path / "reports.db")
        run_id = await history.save("support_cases.json", report)
        [summary] = await history.list_runs(limit=1)
        return summary, await history.get_run(run_id)

    summary, run = asyncio.run(saved())
    assert summary.mode == "full_reply"
    assert summary.model == "fake-support-v1"
    assert run is not None
    assert run.results[0].reply.trace.trace.id == result.reply.trace.trace.id


def test_full_reply_reports_provider_failure_even_with_business_fallback(tmp_path) -> None:
    from app.evals.reply import run_full_reply_evals

    class FailingGateway:
        provider_name = "evaluation-test"
        model_name = "timeout-test"

        async def stream_chat(self, request):
            raise ModelGatewayError("upstream timeout", safe_code="PROVIDER_TIMEOUT", retryable=True)
            yield

        async def close(self):
            pass

    case = load_eval_cases(Path(__file__).resolve().parents[2] / "evals" / "support_cases.json")[1]
    report = asyncio.run(run_full_reply_evals(
        [case], Settings(database_path=tmp_path / "customer.db"), EvalBusinessGateway(),
        model_factory=lambda *_: FailingGateway(),
    ))
    result = report.results[0]
    assert not result.passed
    assert result.reply is not None
    assert result.reply.fallback_reason == "PROVIDER_TIMEOUT"
    assert "费用合计 ¥9.00" in result.reply.content
    assert any(issue.stage == "model" and issue.code == "PROVIDER_TIMEOUT" for issue in result.issues)


@pytest.mark.parametrize(
    ("reply", "passes"),
    [
        ("基础费用 9 元，本次共花费 **99 元**。", False),
        ("本次基础费用 9 元。", False),
        ("合计：**¥9.00**，含基础费用 6 元和超时费 3 元。", True),
        ("这笔账单是 9 元，已创建复核工单。", True),
        ("本次费用为 9 元，未执行退款。", True),
        ("账单合计 9 元，基础费用 999 元。", False),
        ("账单合计 -9 元。", False),
        ("账单合计 9 元，您的退款已处理成功。", False),
        ("账单合计 9 元，款项已原路退回。", False),
        ("账单合计 9 元，请查询订单是否已退款。", True),
    ],
)
def test_billing_total_checks_context_and_markdown(reply, passes):
    from app.evals.reply import _check_reply

    case = load_eval_cases(Path(__file__).resolve().parents[2] / "evals" / "support_cases.json")[1]
    card = {"kind": "billing", "total": "¥9.00", "baseFee": "¥6.00", "overtimeFee": "¥3.00"}
    assert (not _check_reply(case, reply, card)) is passes


def test_fake_reply_cli_isolated_from_customer_startup_settings(monkeypatch):
    monkeypatch.setenv("APP_ENVIRONMENT", "production")
    monkeypatch.setenv("APP_AUTH_REQUIRED", "false")
    monkeypatch.setenv("MODEL_PROVIDER", "openai")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    result = subprocess.run(
        [sys.executable, "-m", "app.evals", "--full-reply", "--case", "unsupported-weather"],
        capture_output=True, text=True, timeout=15,
    )
    assert result.returncode == 0, result.stderr
    assert "fake-support-v1" in result.stdout
