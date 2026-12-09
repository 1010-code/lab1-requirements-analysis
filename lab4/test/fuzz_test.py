"""Small Windows-compatible fuzz harness for input validation and the CLI token flow."""

from __future__ import annotations

import json
import random
import string
from pathlib import Path

from yitong.app import Application
from yitong.errors import ValidationError
from yitong.utils import (
    csv_safe,
    normalize_datetime_iso,
    normalize_request_id,
    parse_datetime,
    parse_member_shares,
    parse_money,
)


randomizer = random.Random(20261209)
alphabet = string.printable + "一二三四五六七八九十金额记录"
unexpected = []
for index in range(3000):
    value = "".join(randomizer.choice(alphabet) for _ in range(randomizer.randint(0, 20)))
    for function in (
        parse_money,
        parse_datetime,
        normalize_request_id,
        parse_member_shares,
        csv_safe,
        normalize_datetime_iso,
    ):
        try:
            function(value)
        except (TypeError, ValueError):
            pass
        except Exception as exc:  # noqa: BLE001 - fuzzing records unexpected exceptions
            unexpected.append({"case": index, "function": function.__name__, "value": value, "error": repr(exc)})

app = Application.create(":memory:")
regression_cases = []
try:
    owner = app.auth.register("fuzz_owner", "模糊测试用户", "Passw0rd!")
    session = app.auth.create_session("fuzz_owner", "Passw0rd!")
    if not session["token"].startswith("yt_"):
        unexpected.append({"case": "token-prefix", "error": session["token"]})
    ledger = app.ledger.create_ledger(owner.user_id, "模糊测试账本")
    membership = app.ledger.list_members(owner.user_id, ledger.ledger_id)[0]
    try:
        app.records.add_record(
            owner.user_id,
            ledger.ledger_id,
            "EXPENSE",
            "10.00",
            "餐饮",
            "2026-12-01T12:00:00+08:00",
            "非法分摊回归",
            membership.member_id,
            {membership.member_id: None},
            "fuzz-regression-share",
        )
    except ValidationError as exc:
        regression_cases.append({"name": "non_numeric_share", "after_fix": str(exc)})
    except Exception as exc:  # noqa: BLE001 - unexpected crash is reported
        unexpected.append({"case": "non_numeric_share", "error": repr(exc)})
finally:
    app.close()

result = {
    "seed": 20261209,
    "random_cases": 3000,
    "unexpected_exceptions": unexpected,
    "regression_cases": regression_cases,
}
out = Path(__file__).with_name("fuzz-result.json")
out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(result, ensure_ascii=False, indent=2))
if unexpected:
    raise SystemExit(1)
