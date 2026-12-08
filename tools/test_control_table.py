"""The shared control table: product-relative positions, indicators never pressed, drafts never used."""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from control_table import ControlError, check_operation, describe, parse_operation, validate  # noqa: E402

TABLE = {
    "schema": "uta-product-controls/v1",
    "sku": "TEST-1",
    "status": "confirmed",
    "confirmed_by": "owner",
    "confirmed_at": "2026-12-07",
    "orientation": "面对面板丝印、文字正立时的左右",
    "controls": [
        {"id": "m", "kind": "button", "label": "M", "position": "面板上排左键",
         "actions": [{"gesture": "short_press", "effect": "切换出水模式", "status": "confirmed"},
                     {"gesture": "long_press", "effect": "冲洗", "status": "unverified"}]},
        {"id": "power", "kind": "button", "label": "电源键（⏻ 图标）", "position": "面板上排右键",
         "actions": [{"gesture": "short_press", "effect": "开机或关机", "status": "confirmed"}]},
        {"id": "power_level", "kind": "indicator", "label": "POWER（电池图标）", "position": "面板下排最右",
         "not_to_confuse": "电量指示灯，不是电源键"},
    ],
}


def table(**changes):
    data = copy.deepcopy(TABLE)
    data.update(changes)
    return data


class ControlTableTest(unittest.TestCase):
    def test_a_confirmed_press_passes(self):
        control, action = check_operation(validate(table()), "power", "short_press")
        self.assertEqual((control["id"], action["effect"]), ("power", "开机或关机"))

    def test_an_indicator_is_never_pressed(self):
        with self.assertRaisesRegex(ControlError, "indicator"):
            check_operation(validate(table()), "power_level", "short_press")

    def test_a_draft_table_blocks_every_press(self):
        with self.assertRaisesRegex(ControlError, "draft"):
            check_operation(validate(table(status="draft")), "power", "short_press")

    def test_unverified_or_unlisted_gestures_are_refused(self):
        data = validate(table())
        with self.assertRaisesRegex(ControlError, "not confirmed"):
            check_operation(data, "m", "long_press")
        with self.assertRaisesRegex(ControlError, "no double_press"):
            check_operation(data, "m", "double_press")
        with self.assertRaisesRegex(ControlError, "no control"):
            check_operation(data, "reset", "short_press")

    def test_positions_relative_to_a_picture_are_refused(self):
        data = table()
        data["controls"][0]["position"] = "画面左侧"
        with self.assertRaisesRegex(ControlError, "relative to the product"):
            validate(data)
        with self.assertRaisesRegex(ControlError, "orientation"):
            validate(table(orientation="以画面为准"))

    def test_a_lookalike_indicator_must_say_it_is_not_the_key(self):
        data = table()
        del data["controls"][2]["not_to_confuse"]
        with self.assertRaisesRegex(ControlError, "not_to_confuse"):
            validate(data)

    def test_indicators_have_no_actions_and_keys_need_one(self):
        data = table()
        data["controls"][2]["actions"] = [{"gesture": "short_press", "effect": "x", "status": "confirmed"}]
        with self.assertRaisesRegex(ControlError, "cannot be operated"):
            validate(data)
        data = table()
        data["controls"][0]["actions"] = []
        with self.assertRaisesRegex(ControlError, "at least one action"):
            validate(data)

    def test_confirmed_tables_name_who_confirmed(self):
        data = table()
        del data["confirmed_by"]
        with self.assertRaisesRegex(ControlError, "confirmed_by"):
            validate(data)

    def test_operation_text_and_summary(self):
        self.assertEqual(parse_operation("power short_press"), ("power", "short_press"))
        with self.assertRaises(ControlError):
            parse_operation("press the power key")
        summary = describe(validate(table()))
        self.assertIn("只是指示，不能按", summary)
        self.assertIn("未经实拍核实", summary)


if __name__ == "__main__":
    unittest.main()
