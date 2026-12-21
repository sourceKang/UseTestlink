from __future__ import annotations

import unittest

from testlink_agent_core.errors import TestLinkError
from testlink_agent_core.handlers.query import list_test_cases


def cases(count: int) -> list[dict]:
    return [
        {
            "id": str(100 + index),
            "parent_id": "9",
            "node_type_id": "3",
            "node_order": str(index),
            "node_table": "testcases",
            "name": f"Case {index}",
            "external_id": f"PRJ-{index}",
        }
        for index in range(count)
    ]


class FakeClient:
    def __init__(self, records: list[dict]) -> None:
        self.records = records
        self.calls: list[dict] = []

    def get_suite_cases(self, testsuite_id, *, deep=True, details="full"):
        self.calls.append({"suite": testsuite_id, "deep": deep, "details": details})
        return self.records


class FakeResolver:
    def resolve_project(self, name):
        return {"id": "1", "name": name, "prefix": "PRJ"}

    def resolve_suite(self, project, name):
        return {"id": "9", "name": name}


def run(client, **kwargs):
    return list_test_cases(client, FakeResolver(), project="Product", suite_id="9", **kwargs)


class ListTestCasesTests(unittest.TestCase):
    def test_default_is_simple_with_compact_rows(self) -> None:
        client = FakeClient(cases(3))
        result = run(client)

        self.assertEqual("simple", client.calls[0]["details"])
        self.assertEqual({"external_id": "PRJ-0", "testcase_id": "100", "name": "Case 0"}, result["test_cases"][0])
        self.assertEqual((3, 3, None), (result["total_count"], result["case_count"], result["next_offset"]))

    def test_pages_follow_next_offset_until_none(self) -> None:
        client = FakeClient(cases(450))
        seen: list[str] = []
        offset = 0
        while offset is not None:
            page = run(client, offset=offset)
            seen.extend(row["external_id"] for row in page["test_cases"])
            offset = page["next_offset"]

        self.assertEqual([f"PRJ-{index}" for index in range(450)], seen)
        self.assertEqual(3, len(client.calls))

    def test_limit_and_offset_select_a_page(self) -> None:
        page = run(FakeClient(cases(10)), limit=4, offset=8)

        self.assertEqual(["PRJ-8", "PRJ-9"], [row["external_id"] for row in page["test_cases"]])
        self.assertEqual((10, 8, 4, None), (page["total_count"], page["offset"], page["limit"], page["next_offset"]))

    def test_full_keeps_the_raw_record(self) -> None:
        client = FakeClient(cases(2))
        page = run(client, details="full")

        self.assertEqual("full", client.calls[0]["details"])
        self.assertEqual("testcases", page["test_cases"][0]["raw"]["node_table"])

    def test_invalid_paging_or_details_is_rejected_before_reading(self) -> None:
        client = FakeClient(cases(2))
        for kwargs in ({"limit": 0}, {"limit": 1001}, {"offset": -1}, {"limit": "x"}, {"limit": True}, {"details": "all"}):
            with self.subTest(kwargs=kwargs), self.assertRaises(TestLinkError):
                run(client, **kwargs)
        self.assertEqual([], client.calls)


if __name__ == "__main__":
    unittest.main()
