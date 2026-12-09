"""REST режима тестирования: `/api/admin/test/*` (задача 37).

Id действующего берётся ТОЛЬКО из initData (`Staff.id`); ни в пути, ни в теле нет id цели,
поэтому действие над другим человеком невозможно по построению (тест обходит маршруты).
"""

from fastapi import APIRouter, Depends

from app.features.admin import schemas as s
from app.features.admin import test_actions, testing
from app.features.admin.api import Staff, _confirmed, _run, need

router = APIRouter()

DEP_TEST = Depends(need("test"))


async def _status(actor: int) -> dict:
    return await _run(testing.status(actor))


@router.get("/admin/test", response_model=s.AdminTestStatusOut)
async def get_test(staff: Staff = DEP_TEST):
    return await _status(staff.id)


@router.put("/admin/test/plan", response_model=s.AdminTestStatusOut)
async def put_plan(body: s.AdminTestPlanIn, staff: Staff = DEP_TEST):
    await _run(testing.set_plan(staff.id, body.plan, body.hours))
    return await _status(staff.id)


@router.delete("/admin/test/plan", response_model=s.AdminTestStatusOut)
async def delete_plan(staff: Staff = DEP_TEST):
    await _run(testing.clear_plan(staff.id))
    return await _status(staff.id)


@router.put("/admin/test/sim", response_model=s.AdminTestStatusOut)
async def put_sim(body: s.AdminTestSimIn, staff: Staff = DEP_TEST):
    await _run(testing.set_sim(staff.id, body.service, body.state))
    return await _status(staff.id)


@router.delete("/admin/test/sim", response_model=s.AdminTestStatusOut)
async def delete_sim(staff: Staff = DEP_TEST):
    await _run(testing.clear_sim(staff.id))
    return await _status(staff.id)


@router.post("/admin/test/onboarding", response_model=s.AdminTestStatusOut)
async def post_onboarding(body: s.AdminConfirm, staff: Staff = DEP_TEST):
    _confirmed(body)
    await _run(testing.reset_onboarding(staff.id))
    await test_actions.hint_onboarding(test_actions.main_bot(), staff.id)
    return await _status(staff.id)


@router.post("/admin/test/reset", response_model=s.AdminTestResetOut)
async def post_reset(body: s.AdminConfirm, staff: Staff = DEP_TEST):
    _confirmed(body)
    return await _run(test_actions.reset_data(staff.id))


@router.post("/admin/test/notify", response_model=s.AdminTestNotifyOut)
async def post_notify(body: s.AdminTestNotifyIn, staff: Staff = DEP_TEST):
    sent, failed = await _run(
        test_actions.send_samples(test_actions.main_bot(), staff.id, body.code)
    )
    return {"sent": sent, "failed": failed}
