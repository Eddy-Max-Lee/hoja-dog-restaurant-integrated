"""Closed-place filtering, presentation guidance, report_place_status."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hoja_mcp import PRESENTATION, InMemoryPlaceRepository
from place_repository import (PostgresPlaceRepository, decide_resulting_status,
                              normalize_place_key, validate_evidence_url)
from test_place_repository import FakeConn

OWNER = "hoja:user:demo"
OTHER = "hoja:user:someone-else"


def repo_with_closed():
    repo = InMemoryPlaceRepository([
        {"id": "1", "name": "米與多蜜", "area": "台北市松山區東興路23號",
         "address": "台北市松山區東興路23號", "tags": ["漢堡排"],
         "diary": "我的食記", "owner": OWNER},
        {"id": "2", "name": "阿婆拉麵", "area": "台北市中正區",
         "address": "台北市中正區", "tags": ["拉麵"],
         "diary": "我的食記", "owner": OWNER},
    ])
    repo.report_place_status(
        OWNER, place_id="1", name="米與多蜜",
        address="台北市松山區東興路23號", status="permanently_closed",
        evidence_url="https://www.mirrormedia.mg/story/20251113edi041",
        successor_name="米與多蜜南港店",
        successor_address="台北市南港區經貿二路131號6樓", confirm=True)
    return repo


class FilteringTests(unittest.TestCase):
    def test_permanently_closed_excluded_by_default(self):
        result = repo_with_closed().search_with_status(OWNER, "", 20)
        self.assertEqual([p["name"] for p in result["places"]], ["阿婆拉麵"])
        self.assertEqual(result["excluded_closed_count"], 1)
        excluded = result["excluded_closed"][0]
        self.assertEqual(excluded["name"], "米與多蜜")
        self.assertEqual(excluded["successor_name"], "米與多蜜南港店")
        self.assertIn("mirrormedia", excluded["evidence_url"])

    def test_include_closed_lists_it_with_status(self):
        result = repo_with_closed().search_with_status(
            OWNER, "", 20, include_closed=True)
        statuses = {p["name"]: p["business_status"] for p in result["places"]}
        self.assertEqual(statuses["米與多蜜"], "permanently_closed")
        self.assertEqual(statuses["阿婆拉麵"], "unknown")  # old data default
        self.assertEqual(result["excluded_closed_count"], 0)

    def test_presentation_block(self):
        self.assertIn("owner", PRESENTATION["do_not_list"])
        self.assertTrue(any("report_place_status" in r
                            for r in PRESENTATION["rules"]))
        self.assertTrue(any("unknown" in r for r in PRESENTATION["rules"]))


class ReportTests(unittest.TestCase):
    def test_single_report_only_reported_closed(self):
        repo = repo_with_closed()
        out = repo.report_place_status(
            OTHER, place_id="2", name="阿婆拉麵", address="台北市中正區",
            status="permanently_closed",
            evidence_url="https://example.com/news")
        self.assertEqual(out["business_status"], "reported_closed")
        self.assertFalse(out["confirmed"])
        # Still visible (flagged), not excluded yet.
        names = [p["name"] for p in
                 repo.search_with_status(OWNER, "", 20)["places"]]
        self.assertIn("阿婆拉麵", names)

    def test_second_distinct_reporter_confirms(self):
        repo = repo_with_closed()
        repo.report_place_status(
            OTHER, place_id="2", name="阿婆拉麵", address="台北市中正區",
            status="permanently_closed",
            evidence_url="https://example.com/a")
        out = repo.report_place_status(
            "hoja:user:third", place_id="2", name="阿婆拉麵",
            address="台北市中正區", status="permanently_closed",
            evidence_url="https://example.com/b")
        self.assertEqual(out["business_status"], "permanently_closed")

    def test_owner_confirm_and_reopen(self):
        repo = repo_with_closed()
        out = repo.report_place_status(
            OTHER, place_id="1", name="米與多蜜",
            address="台北市松山區東興路23號", status="open",
            evidence_url="https://example.com/reopen")
        self.assertEqual(out["business_status"], "permanently_closed")
        out = repo.report_place_status(
            OWNER, place_id="1", name="米與多蜜",
            address="台北市松山區東興路23號", status="open", confirm=True)
        self.assertEqual(out["business_status"], "open")

    def test_unknown_place_and_bad_evidence_rejected(self):
        repo = repo_with_closed()
        out = repo.report_place_status(
            OWNER, place_id="x", name="不存在的店", address="台北市",
            status="permanently_closed")
        self.assertEqual(out["error"], "place_not_found_or_no_access")
        out = repo.report_place_status(
            OWNER, place_id="2", name="阿婆拉麵", address="台北市中正區",
            status="permanently_closed", evidence_url="javascript:alert(1)")
        self.assertIn("http", out["error"])

    def test_decide_and_validate_helpers(self):
        self.assertEqual(
            decide_resulting_status("unknown", "temporarily_closed",
                                    is_owner=False, confirm=False,
                                    prior_reporters=set(), reporter="a"),
            "temporarily_closed")
        with self.assertRaises(ValueError):
            validate_evidence_url("ftp://example.com/x")
        self.assertEqual(normalize_place_key(" 米 與 多蜜 ", "台北市 松山區"),
                         "米與多蜜|台北市松山區")


class PostgresStatusTests(unittest.TestCase):
    def test_search_without_status_table_is_unknown_not_filtered(self):
        # FakeConn has no hoja_place_status table: search must still work
        # and filter nothing (pre-migration deploy).
        repo = PostgresPlaceRepository(lambda: FakeConn(), cutover_ready=False)
        result = repo.search_with_status("hoja:user:U1", "拉麵", 10)
        self.assertEqual([p["name"] for p in result["places"]],
                         ["阿婆拉麵", "群組拉麵"])
        self.assertTrue(all(p["business_status"] == "unknown"
                            for p in result["places"]))
        self.assertEqual(result["excluded_closed_count"], 0)

    def test_report_on_inaccessible_place_rejected(self):
        repo = PostgresPlaceRepository(lambda: FakeConn(), cutover_ready=False)
        out = repo.report_place_status(
            "hoja:user:U1", place_id="4", name="別人拉麵", address="高雄市",
            status="permanently_closed",
            evidence_url="https://example.com/news")
        self.assertEqual(out["error"], "place_not_found_or_no_access")


if __name__ == "__main__":
    unittest.main()
