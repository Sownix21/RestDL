import ast
import asyncio
import logging
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from helpers.cancellation import check_cancelled


def load_handlers(*names, **context):
    """Execute production handlers without starting Telegram clients."""
    tree = ast.parse((Path(__file__).resolve().parents[1] / "main.py").read_text(encoding="utf-8"))
    nodes = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in names]
    for node in nodes:
        node.decorator_list = []
    context.update(asyncio=asyncio, Message=object, logger=logging.getLogger(__name__))
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "main_handlers", "exec"), context)
    return context


class StopPropagation(Exception):
    pass


class TaskControlTests(unittest.IsolatedAsyncioTestCase):
    async def test_registration_enforces_limit_and_releases_idle_user_bucket(self):
        env = load_handlers("track_task", "can_queue_user_task", Config=SimpleNamespace(MAX_USER_TASKS=1),
                            RUNNING_TASKS=set(), USER_TASKS={}, SHUTDOWN_IN_PROGRESS=False)
        first = env["track_task"](asyncio.sleep(0), 12)
        extra = asyncio.sleep(0)
        self.assertIsNone(env["track_task"](extra, 12))
        self.assertIsNone(extra.cr_frame)
        other = env["track_task"](asyncio.sleep(0), 13)
        await asyncio.gather(first, other)
        await asyncio.sleep(0)
        self.assertEqual(env["USER_TASKS"], {})

    async def test_copied_keyboard_cannot_act_outside_private_chat(self):
        env = load_handlers("handle_callback", Client=object, CallbackQuery=object,
                            user_language=lambda _: "en", tr=lambda *_: "Open private chat",
                            handle_ui_callback=AsyncMock())
        query = SimpleNamespace(data="ui:settings", from_user=SimpleNamespace(id=5),
                                answer=AsyncMock(), message=SimpleNamespace(chat=SimpleNamespace(id=-100123)))
        await env["handle_callback"](None, query)
        env["handle_ui_callback"].assert_not_awaited()
        query.answer.assert_awaited_once_with("Open private chat", show_alert=True)

    async def test_back_discards_only_the_callers_pending_prompt(self):
        db = SimpleNamespace(clear_conversation_state=Mock())
        manager = SimpleNamespace(cancel_pending=AsyncMock(), disconnect=AsyncMock())
        env = load_handlers("handle_ui_callback", "leave_prompt", CallbackQuery=object,
                            user_language=lambda _: "fa", db=db, session_manager=manager,
                            show_main=AsyncMock(), cancel_user_tasks=AsyncMock())
        query = SimpleNamespace(data="ui:main", from_user=SimpleNamespace(id=31),
                                answer=AsyncMock(), message=object())
        await env["handle_ui_callback"](query)
        db.clear_conversation_state.assert_called_once_with(31)
        manager.cancel_pending.assert_awaited_once_with(31)
        manager.disconnect.assert_not_awaited()
        env["cancel_user_tasks"].assert_not_awaited()

    async def test_retry_does_not_send_to_previous_admin_or_duplicate_on_cleanup_failure(self):
        transport = AsyncMock()
        db = Mock()
        deliveries = [SimpleNamespace(id=i, admin_chat_id=uid, attempts=0, file_path="temp")
                      for i, uid in enumerate([33, 44])]
        db.get_pending_admin_deliveries.return_value = deliveries
        env = load_handlers("admin_delivery_worker", Config=SimpleNamespace(ADMIN_USER_ID=44),
                            session_manager=SimpleNamespace(active_user_ids=set),
                            USER_TASKS={}, user_downloaders={}, db=db, _send_admin_delivery=transport,
                            os=SimpleNamespace(remove=Mock(side_effect=PermissionError())))
        env["asyncio"] = SimpleNamespace(sleep=AsyncMock(side_effect=asyncio.CancelledError),
                                         CancelledError=asyncio.CancelledError)
        with self.assertRaises(asyncio.CancelledError):
            await env["admin_delivery_worker"]()
        transport.assert_awaited_once_with(deliveries[1])
        self.assertEqual([c.kwargs["status"] for c in db.update_admin_delivery.call_args_list],
                         ["retired", "sent"])

    async def test_inline_cancel_calls_user_cancellation(self):
        cancel = AsyncMock(return_value=2)
        env = load_handlers("handle_ui_callback", CallbackQuery=object,
                            user_language=lambda uid: "en", cancel_user_tasks=cancel,
                            db=SimpleNamespace(clear_conversation_state=Mock()),
                            tr=lambda *a, **k: "Stopped")
        query = SimpleNamespace(data="ui:cancel_jobs", from_user=SimpleNamespace(id=12),
                                answer=AsyncMock(), message=SimpleNamespace(reply=AsyncMock()))
        await env["handle_ui_callback"](query)
        cancel.assert_awaited_once_with(12)

    async def test_old_cancel_button_still_cancels(self):
        cancel = AsyncMock(return_value=1)
        env = load_handlers("handle_callback", Client=object, CallbackQuery=object,
                            user_language=lambda uid: "en", cancel_user_tasks=cancel,
                            db=SimpleNamespace(clear_conversation_state=Mock()),
                            tr=lambda *a, **k: "Stopped")
        query = SimpleNamespace(data="cancel_all", from_user=SimpleNamespace(id=12),
                                answer=AsyncMock(), message=SimpleNamespace(chat=SimpleNamespace(id=12), reply=AsyncMock()))
        await env["handle_callback"](None, query)
        cancel.assert_awaited_once_with(12)

    async def test_stop_aliases_cancel_instead_of_opening_menu(self):
        for command in ("stopdownload", "killall", "cancel"):
            cancel = AsyncMock(return_value=1)
            db = SimpleNamespace(clear_conversation_state=Mock())
            env = load_handlers("route_legacy_commands_to_menu", user_language=lambda uid: "en",
                                cancel_user_tasks=cancel, leave_prompt=AsyncMock(), db=db, tr=lambda *a, **k: "Stopped")
            message = SimpleNamespace(from_user=SimpleNamespace(id=12), command=[command],
                                      reply=AsyncMock(), stop_propagation=Mock(side_effect=StopPropagation))
            with self.assertRaises(StopPropagation):
                await env["route_legacy_commands_to_menu"](None, message)
            cancel.assert_awaited_once_with(12)

    async def test_setforward_argument_is_saved(self):
        save = AsyncMock(return_value=SimpleNamespace(id=-10012, title="Target"))
        env = load_handlers("route_legacy_commands_to_menu", user_language=lambda uid: "en",
                            save_forward_destination=save, leave_prompt=AsyncMock(), db=SimpleNamespace(clear_conversation_state=Mock()),
                            tr=lambda *a, **k: "Saved")
        message = SimpleNamespace(from_user=SimpleNamespace(id=12), command=["setforward", "-10012"],
                                  text="/setforward -10012", reply=AsyncMock(),
                                  stop_propagation=Mock(side_effect=StopPropagation))
        with self.assertRaises(StopPropagation):
            await env["route_legacy_commands_to_menu"](None, message)
        save.assert_awaited_once_with(12, "-10012")

    async def test_cancelling_one_user_does_not_stop_another(self):
        one = asyncio.create_task(asyncio.sleep(60))
        two = asyncio.create_task(asyncio.sleep(60))
        await asyncio.sleep(0)
        env = load_handlers("cancel_user_tasks", USER_TASKS={1: {one}, 2: {two}})
        try:
            self.assertEqual(await env["cancel_user_tasks"](1), 1)
            self.assertTrue(one.cancelled())
            self.assertFalse(two.done())
        finally:
            two.cancel()
            await asyncio.gather(two, return_exceptions=True)

    async def test_swallowed_transfer_cancellation_stops_before_next_item(self):
        started = asyncio.Event()
        continued = []
        async def transfer():
            started.set()
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                pass  # Simulate an SDK that swallows task cancellation.
            check_cancelled()
            continued.append(True)
        task = asyncio.create_task(transfer())
        await started.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(continued, [])
