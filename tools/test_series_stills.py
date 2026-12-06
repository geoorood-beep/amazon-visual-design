import unittest

from product_lock import LockError, RULES_VERSION, check_exports
from series_stills import validate_still_series


def still(state, detail=None, references=()):
    return {"state": state, "references": references,
            "composition": {"spatial": {"details": {"power": detail} if detail else {}}}}


def detail(appearance="off", text="POWER", asset_id="control", visible=True):
    return {"part": "control", "asset_id": asset_id, "text": text, "appearance": appearance, "visible": visible}


class StillSeriesTest(unittest.TestCase):
    def setUp(self):
        self.data = {"workflow": "style", "rules_version": RULES_VERSION["style"],
                     "assets": {"on_ref": {"role": "state", "state": "active"},
                                "off_ref": {"role": "state", "state": "off"}},
                     "units": {"S1": still("off", detail()), "S2": still("off", detail())}}

    def test_missing_detail_blocks_export_but_explicit_occlusion_passes_series(self):
        self.data["units"]["S2"] = still("off")
        with self.assertRaisesRegex(LockError, "S2: product detail missing from the shot plan: power"):
            check_exports(self.data, {"S1": [], "S2": []})
        self.data["units"]["S2"] = still("off", detail(visible=False))
        validate_still_series(self.data)

    def test_same_state_change_is_rejected(self):
        self.data["units"]["S2"] = still("off", detail(appearance="on", asset_id="off_ref"), ("off_ref",))
        with self.assertRaisesRegex(LockError, "product detail differs from S1 in the same state off"):
            validate_still_series(self.data)

    def test_intended_state_change_requires_approved_state_specific_references(self):
        self.data["units"]["S2"] = still("active", detail(appearance="on", asset_id="on_ref"), ("on_ref",))
        with self.assertRaisesRegex(LockError, "S1/power: changing this detail requires an approved reference"):
            validate_still_series(self.data)
        self.data["units"]["S1"] = still("off", detail(asset_id="off_ref"), ("off_ref",))
        validate_still_series(self.data)

        self.data["units"]["S2"] = still("active", detail(appearance="on", text="ON", asset_id="on_ref"), ("on_ref",))
        with self.assertRaisesRegex(LockError, "S2/power: product text differs from S1"):
            validate_still_series(self.data)


if __name__ == "__main__":
    unittest.main()
