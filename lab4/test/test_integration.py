"""Integration tests that connect authentication, ledger, record, settlement, and reporting modules."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from yitong.app import Application
from yitong.models import Permission


class LedgerIntegrationTest(unittest.TestCase):
    def test_full_ledger_flow_connects_five_modules(self) -> None:
        app = Application.create(":memory:")
        try:
            owner = app.auth.register("int_owner", "集成账本管理员", "Passw0rd!")
            member = app.auth.register("int_member", "集成成员", "Passw0rd!")
            ledger = app.ledger.create_ledger(owner.user_id, "集成测试账本")
            invite = app.ledger.invite(owner.user_id, ledger.ledger_id, member.account)
            membership = app.ledger.accept_invitation(
                member.user_id, invite.invitation_id
            )
            app.ledger.set_permission(
                owner.user_id,
                ledger.ledger_id,
                membership.member_id,
                Permission.AUDIT.value,
                True,
            )
            members = app.ledger.list_members(owner.user_id, ledger.ledger_id)
            owner_member = next(
                item for item in members if item.user_id == owner.user_id
            )
            member_member = next(
                item for item in members if item.user_id == member.user_id
            )
            record = app.records.add_record(
                owner.user_id,
                ledger.ledger_id,
                "EXPENSE",
                "100.00",
                "集成餐饮",
                "2026-12-01T12:00:00+08:00",
                "集成测试记录",
                owner_member.member_id,
                {
                    owner_member.member_id: 5000,
                    member_member.member_id: 5000,
                },
                "integration-record-1",
            )
            approved = app.records.approve_record(member.user_id, record.record_id)
            self.assertEqual(approved.status, "APPROVED")
            correction = app.records.create_correction(
                owner.user_id,
                record.record_id,
                "10.00",
                "INCREASE",
                "integration-correction-1",
            )
            app.records.approve_correction(member.user_id, correction.correction_id)
            settlement = app.settlements.start(owner.user_id, ledger.ledger_id)
            app.settlements.confirm(owner.user_id, settlement.settlement_id)
            final = app.settlements.confirm(member.user_id, settlement.settlement_id)
            self.assertEqual(final["settlement"].status, "COMPLETED")
            self.assertIsNotNone(final["snapshot"])
            with tempfile.TemporaryDirectory() as temp_dir:
                stats_path = app.reporting.export_statistics_csv(
                    owner.user_id, ledger.ledger_id, Path(temp_dir) / "stats.csv"
                )
                settlement_path = app.reporting.export_settlement_csv(
                    owner.user_id,
                    settlement.settlement_id,
                    Path(temp_dir) / "settlement.csv",
                )
                self.assertTrue(stats_path.exists())
                self.assertTrue(settlement_path.exists())
            logs = app.audit.list_for_ledger(owner.user_id, ledger.ledger_id)
            self.assertTrue(any(item.action == "COMPLETE_SETTLEMENT" for item in logs))
        finally:
            app.close()


if __name__ == "__main__":
    unittest.main()
