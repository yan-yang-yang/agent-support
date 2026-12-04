from __future__ import annotations

from typing import Any

from ..tools.types import StationFaultRecord


def borrow_fault_reply(
    station_name: str, report: StationFaultRecord | None, alternative: str | None,
) -> tuple[str, dict[str, Any]]:
    reply = "抱歉，耽误您借伞了。"
    status = report.status if report else "not_recorded"
    if status == "unavailable":
        reply += f"{station_name}的设备已暂时停用，运营人员会安排检修。"
    elif status == "suspected":
        reply += f"已登记{station_name}设备疑似故障，运营人员会跟进检修。"
    elif status == "resolved":
        reply += f"{station_name}的这条报修已处理。如果仍无法借伞，请再反馈。"
    else:
        reply += f"暂时未能登记{station_name}的故障，请稍后重试。"
    if alternative:
        reply += f"如果急用伞，可以前往附近的{alternative}。"
    return reply, {"kind": "maintenance_report", "station": station_name, "status": status}
