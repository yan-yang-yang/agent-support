from __future__ import annotations

import hmac
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from ..business import BusinessGateway, BusinessGatewayError
from ..evals.history import EvalHistory, EvalRun, EvalRunSummary
from ..model_gateway.protocol import ModelGateway
from ..observability.repository import TraceRepository
from ..observability.types import TraceStatus
from ..schemas import StationFaultDTO, TraceDetailDTO
from .metrics import AdminTraceQueries
from .model_test import create_model_test_router


def create_admin_router(
    token: str,
    repository: TraceRepository,
    eval_history: EvalHistory,
    model_test_gateway: ModelGateway,
    business_gateway: BusinessGateway,
) -> APIRouter:
    token_bytes = token.encode()
    if len(token_bytes) < 32 or not token.isascii() or any(char.isspace() for char in token):
        raise ValueError("APP_ADMIN_TOKEN must contain at least 32 ASCII characters without whitespace")
    bearer = HTTPBearer(auto_error=False)
    no_cache = {"Cache-Control": "no-store"}

    def require_admin(
        response: Response,
        credential: HTTPAuthorizationCredentials | None = Depends(bearer),
    ) -> None:
        if not credential or not hmac.compare_digest(credential.credentials.encode(), token_bytes):
            raise HTTPException(401, "管理员凭据无效", headers={**no_cache, "WWW-Authenticate": "Bearer"})
        response.headers.update(no_cache)

    router = APIRouter(prefix="/api/v1/admin", tags=["admin"], dependencies=[Depends(require_admin)])
    router.include_router(create_model_test_router(model_test_gateway))
    queries = AdminTraceQueries(repository)

    @router.get("/overview")
    async def overview(days: int = Query(default=7, ge=1, le=31)) -> dict[str, object]:
        return await queries.overview(days)

    @router.get("/traces")
    async def traces(
        days: int = Query(default=7, ge=1, le=31),
        page: int = Query(default=1, ge=1, le=100_000),
        limit: int = Query(default=20, ge=1, le=100),
        status: TraceStatus | None = None,
        scenario: str | None = Query(default=None, max_length=80),
        safe_fallback: bool | None = None,
        trace_id: str | None = Query(default=None, max_length=80),
    ) -> dict[str, object]:
        return await queries.traces(
            days=days, page=page, limit=limit, status=status, scenario=scenario,
            safe_fallback=safe_fallback, trace_id=trace_id,
        )

    @router.get("/traces/{trace_id}", response_model=TraceDetailDTO)
    async def trace_detail(trace_id: str) -> TraceDetailDTO:
        owner = await queries.trace_owner(trace_id)
        detail = await repository.get_detail(trace_id, owner) if owner is not None else None
        if detail is None:
            raise HTTPException(404, "Trace 不存在", headers=no_cache)
        return TraceDetailDTO.model_validate(detail)

    @router.get("/station-faults", response_model=list[StationFaultDTO])
    async def station_faults() -> list[StationFaultDTO]:
        try:
            faults = await business_gateway.list_station_faults()
        except BusinessGatewayError as error:
            raise HTTPException(502, "报修列表暂时无法读取", headers=no_cache) from error
        return [StationFaultDTO.model_validate(fault) for fault in faults]

    @router.post("/station-faults/{fault_id}/resolve", response_model=StationFaultDTO)
    async def resolve_station_fault(fault_id: UUID) -> StationFaultDTO:
        try:
            fault = await business_gateway.resolve_station_fault(str(fault_id))
        except BusinessGatewayError as error:
            raise HTTPException(502, "维修状态暂时无法更新", headers=no_cache) from error
        return StationFaultDTO.model_validate(fault)

    @router.get("/eval-runs", response_model=list[EvalRunSummary])
    async def eval_runs(limit: int = Query(default=30, ge=1, le=100)) -> list[EvalRunSummary]:
        return await eval_history.list_runs(limit)

    @router.get("/eval-runs/{run_id}", response_model=EvalRun)
    async def eval_run(run_id: str) -> EvalRun:
        run = await eval_history.get_run(run_id)
        if run is None:
            raise HTTPException(404, "评测批次不存在", headers=no_cache)
        return run

    return router
