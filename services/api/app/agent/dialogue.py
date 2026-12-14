"""Choose the conversation task before entering its guarded business workflow."""
from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any

from ..model_gateway.protocol import ModelGateway
from ..tasks import LABELS, PendingTask, pending_step
from .clarification import LOCATION_CUE, ORDINAL, is_station_choice_reply, order_id_hints
from .intent import grounded_clues, infer
from .investigation_evidence import investigation_for
from .reviews import cancelled, confirmation_case
from .router import BORROW_FAILURE, CHARGE, CLOSED_BILLING, NEARBY_QUERY, PICKUP_FAILED, borrow_restriction, route_scenario
from .state import Clues
from .tickets import about_ticket


PAUSE = re.compile(r"(?:先|暂时)?(?:暂停(?:一下)?|放一放|放一下|稍后处理|等会儿?再处理|晚点再说)")
RESUME = re.compile(r"^(?:帮我|我们)?(?:继续|恢复|接着)(?:处理|核查|查|说)?(?:刚才|之前|上次|前面)?(?:的)?(?:问题|那件事|那个问题)?")
CORRECTION = re.compile(r"说错|记错|搞错|改成|更正|其实|不是.+[，,]是")


@dataclass
class TurnPlan:
    scenario: str
    text: str
    card: dict[str, Any] | None
    prior: tuple[str, ...]
    action: str = "start"
    source: str = "rule"
    clues: Clues = field(default_factory=dict)
    fallback: str | None = None
    direct: tuple[str, str, str] | None = None
    investigation: bool = False
    confirm_station: bool = False

    def trace(self) -> dict:
        return {"source": self.source, "action": self.action, "slots": sorted(self.clues),
                "fallback_code": self.fallback}


def _resume(text: str, paused: list[PendingTask]) -> TurnPlan | None:
    match = RESUME.match(text)
    if not match:
        return None
    suffix = text[match.end():]
    named = next((case for case, label in LABELS.items() if suffix.startswith(label)), None)
    if named:
        suffix = suffix[len(LABELS[named]):]
    elif text.startswith(("继续计费", "继续扣", "继续收费")):
        return None
    elif suffix and match.end() == 2 and not suffix.startswith(("，", ",")):
        return None
    task = next((item for item in paused if not named or item.scenario == named), None)
    if not task:
        return TurnPlan("unknown", text, None, (), action="retry", direct=(
            "没有找到可继续的事项，请再描述一下遇到的问题。", "task_unavailable", "无匹配的暂停任务或任务已过期。"))
    # Keep the resume command in the original input. Never strip it to form a confirmation.
    plan = TurnPlan(task.scenario, text, task.card, (), action="resume")
    if task.scenario in {"return_pending", "pickup_charge"}:
        return plan  # re-read the active order and receipt, merging any new clues
    if task.step == "submit":
        if task.scenario in {"return_overcharge", "duplicate_payment"}:
            plan.text = "请再查一下"
            plan.investigation = True
        return plan
    if not suffix or task.scenario == "borrow_unavailable":
        plan.direct = (task.card["prompt"], "task_resumed", "恢复上次待回答的问题，候选项将在选择后重新核对。")
    return plan


def _fixed_reply(text: str, card: dict) -> bool:
    options = [*card.get("options", []), card.get("alternative") or {}]
    return bool(any(text == item.get("reply") for item in options)
                or is_station_choice_reply(text) or ORDINAL.fullmatch(text) or order_id_hints(text))


async def prepare_turn(
    *, user_id: str, conversation_id: str, request_id: str, text: str, prior: tuple[str, ...],
    previous_card: dict | None, tasks: list[PendingTask], gateway: ModelGateway | None,
    allow_investigation: bool,
) -> TurnPlan:
    compact = "".join(text.split()).rstrip("。.!！")
    waiting = next((item for item in tasks if item.status == "waiting"), None)
    paused = [item for item in tasks if item.status == "paused"]
    if about_ticket(text.strip(), previous_card or {}):
        return TurnPlan("ticket_progress", text, previous_card, (), action="switch" if waiting else "start")
    if resume := _resume(compact, paused):
        return resume
    if waiting and PAUSE.fullmatch(compact):
        return TurnPlan(waiting.scenario, text, None, (), action="pause", direct=(
            "已暂停，24 小时内可在本会话继续处理。", "task_paused", "用户主动暂停当前任务。"))
    if cancelled(text) and (waiting or paused):
        task = waiting or paused[0]
        return TurnPlan(task.scenario, text, None, (), action="cancel", direct=(
            "本次申请未提交。如需继续核查，可以再告诉我。" if task.step == "submit" else "已取消本次查询。",
            "review_cancelled", "用户取消了当前事项。"))

    # A history card alone cannot authorise an expired or already paused task.
    if pending_step(previous_card) and (not waiting or previous_card != waiting.card):
        previous_card = None
    confirmation = confirmation_case(text)
    card = previous_card if confirmation or not waiting else waiting.card
    if (not confirmation and prior and PICKUP_FAILED.search(prior[-1]) and CHARGE.search(compact)
            and not re.search(r"另外|另一|其他|还伞|归还|重复扣|两次|两笔", compact)
            and (not waiting or waiting.scenario == "borrow_unavailable")):
        return TurnPlan("pickup_charge", text, None, (), action="refine")
    standalone = route_scenario(text)
    case = route_scenario(text, prior, card)
    fixed = _fixed_reply(compact, card or {})
    demo = investigation_for(user_id, text, card) if allow_investigation else None
    if (card and card.get("case") == "ticket_progress" and card.get("orderId")
            and not confirmation and (demo == "return_overcharge" or case == "billing_dispute")):
        # Keep a follow-up about the displayed order out of the separate settled-order demo.
        return TurnPlan("billing_dispute", text, card, ())
    if confirmation:
        return TurnPlan(confirmation, text, card, (), action="continue" if waiting and waiting.scenario == confirmation else "retry",
                        investigation=bool(demo))
    if (waiting and waiting.scenario != "pickup_charge" and order_id_hints(text)
            and waiting.step != "order" and standalone == "billing_dispute"):
        case = standalone
    if waiting and not fixed:
        # A location or a time in an answer should not by itself start another task.
        new_request = (
            NEARBY_QUERY.search(compact) or re.search(r"附近.*(?:借|还|伞|网点)|哪里.*(?:借|还)", compact)
            or BORROW_FAILURE.search(compact) or CLOSED_BILLING.search(compact)
            or re.search(r"另[外一]|(?:查|看|核对).*(?:账单|订单|扣款|费用)|重复扣|扣了两次", compact)
        )
        if standalone == "pickup_charge" or (new_request and standalone != "unknown"):
            case = standalone
        elif waiting.scenario == "return_pending" and case == "return_failure" and "插回" in compact:
            case = "return_pending"
        elif waiting.scenario == "billing_dispute" and CORRECTION.search(compact):
            case = "billing_dispute"
    plan = TurnPlan(demo or case, text, card, prior, investigation=bool(demo))
    if not demo and not fixed and not borrow_restriction(text) and standalone not in {"profile_update", "pickup_charge"}:
        # Free-form descriptions and compound answers can add information beyond the rule match.
        ambiguous = (standalone == "unknown" or CORRECTION.search(compact)
                     or case in {"billing_dispute", "return_failure"} and not CLOSED_BILLING.search(compact)
                     or case == "return_pending" and (LOCATION_CUE.search(compact) or len(compact) > 18))
        if ambiguous and gateway and gateway.provider_name != "fake" and callable(getattr(gateway, "complete_structured", None)):
            result, error = await infer(
                gateway, text=text, case=waiting.scenario if waiting else None, step=waiting.step if waiting else None,
                request_id=request_id, conversation_id=conversation_id,
            )
            plan.source, plan.fallback = "fallback", error or "UNKNOWN_INTENT"
            if result and result.intent != "unknown":
                plan.source, plan.fallback = "model", None
                plan.clues = grounded_clues(result, text)
                if standalone == "unknown" or (standalone in {"billing_dispute", "return_failure"}
                                                and not CLOSED_BILLING.search(compact)):
                    plan.scenario = result.intent
                if waiting and case == waiting.scenario and (
                    CORRECTION.search(compact) or (standalone == "unknown" and (
                        LOCATION_CUE.search(compact) or re.search(r"点|分钟|[:：]\d{2}|钟前", compact)
                    ))
                ):
                    plan.scenario = case
                if waiting and waiting.scenario == "return_pending" and plan.clues.get("physical") and case == "return_pending":
                    plan.scenario = case
                plan.confirm_station = plan.scenario == "borrow_unavailable"
    if waiting:
        if plan.scenario != waiting.scenario:
            plan.action, plan.card, plan.prior = "switch", None, ()
        else:
            plan.action = "correct" if CORRECTION.search(compact) else "continue"
    return plan
