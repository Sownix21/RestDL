import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import AsyncMock, patch

from pyrogram.enums import NextCodeType, SentCodeType
from pyrogram.types import SentCode
from scripts import generate_session as setup


class TerminalDeliveryTests(unittest.IsolatedAsyncioTestCase):
    def test_no_fallback_and_no_sensitive_metadata_in_output(self):
        sent = SentCode(type=SentCodeType.EMAIL_CODE, phone_code_hash="private-test-value")
        with redirect_stderr(io.StringIO()) as err, redirect_stdout(io.StringIO()) as out:
            setup.report_code_delivery(sent)
        self.assertIn("login email", err.getvalue())
        self.assertIn("did not offer", err.getvalue())
        self.assertNotIn(sent.phone_code_hash, err.getvalue())
        self.assertEqual(out.getvalue(), "")

    async def test_route_is_visible_before_prompt_without_automatic_resend(self):
        sent = SentCode(type=SentCodeType.APP, phone_code_hash="private-test-value",
                        next_type=NextCodeType.SMS, timeout=60)
        client = AsyncMock(is_connected=True, is_initialized=False)
        client.send_code.return_value = sent
        with redirect_stderr(io.StringIO()) as err, redirect_stdout(io.StringIO()) as out:
            def prompt(text):
                if text.startswith("Admin phone"):
                    return "+15550123456"
                self.assertIn("verified Telegram", err.getvalue())
                self.assertIn("after 60 seconds", err.getvalue())
                raise EOFError()

            with patch.object(setup, "Client", return_value=client), patch.object(setup, "terminal_prompt", prompt):
                with self.assertRaises(EOFError):
                    await setup.authorize(1, "synthetic")
        client.send_code.assert_awaited_once()
        client.resend_code.assert_not_awaited()
        client.disconnect.assert_awaited_once()
        self.assertEqual(out.getvalue(), "")
        self.assertNotIn(sent.phone_code_hash, err.getvalue())
