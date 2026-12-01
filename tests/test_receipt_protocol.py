"""receipt.py 的独立协议单元测试。"""

import json
import unittest

from receipt import MAX_RECEIPT_BYTES, ReceiptError, parse_receipt, replay_structured_receipt


IDENTITY = {"task_id": "task-13", "run_id": "run-abc", "agent": "Codex", "model": "Codex Plus"}


def example_receipt(**overrides):
    value = {
        "schema_version": "1.0",
        **IDENTITY,
        "status": "completed",
        "summary": "实现并验证解析器",
        "artifacts": ["receipt.py", "tests/test_receipt_protocol.py"],
        "verification": {
            "commands": ["python -m unittest"], "evidence": ["12 项通过"],
            "tests_passed": 12, "tests_failed": None,
        },
        "questions": [], "risks": [], "next_actions": [],
    }
    value.update(overrides)
    return value


def parse_payload(payload, *, model="Codex Plus"):
    identity = {**IDENTITY, "model": model}
    return parse_receipt(payload, **identity)


class ReceiptProtocolTests(unittest.TestCase):
    def test_historical_conversion_preserves_strict_runtime_validation(self):
        identity = dict(IDENTITY, task_id="13")
        payload = example_receipt(task_id=13)
        payload["verification"]["evidence"] = "实际测试记录"
        raw = json.dumps(payload)
        with self.assertRaisesRegex(ReceiptError, "task_id"):
            parse_receipt(raw, **identity)
        parsed, conversions = replay_structured_receipt(raw, **identity)
        self.assertEqual(parsed.verification["evidence"], ["实际测试记录"])
        self.assertEqual(len(conversions), 2)
        with self.assertRaisesRegex(ReceiptError, "task_id"):
            replay_structured_receipt(raw, **dict(identity, task_id="14"))
        with self.assertRaisesRegex(ReceiptError, "结构化"):
            replay_structured_receipt("任意说明", **identity)

    def test_team_receipt_json(self):
        receipt = parse_payload("TEAM_RECEIPT\n" + json.dumps(example_receipt(), ensure_ascii=False))
        self.assertEqual(receipt.status, "completed")
        self.assertEqual(receipt.artifacts, ("receipt.py", "tests/test_receipt_protocol.py"))
        self.assertEqual(receipt.raw_kind, "team_receipt_json")
        self.assertEqual(receipt.claim, "实现并验证解析器")

    def test_team_receipt_and_fenced_json_and_raw_json(self):
        payload = json.dumps(example_receipt(), ensure_ascii=False)
        cases = [
            ("TEAM_RECEIPT: ```json\n" + payload + "\n```", "team_receipt_fenced_json"),
            ("```json\n" + payload + "\n```", "fenced_json"),
            (payload, "raw_json"),
        ]
        for text, kind in cases:
            with self.subTest(kind=kind):
                self.assertEqual(parse_payload(text).raw_kind, kind)

    def test_embedded_marker_cannot_fall_back_when_schema_is_invalid(self):
        payload = json.dumps(example_receipt())
        text = "说明\nTEAM_RECEIPT\n```json\n" + payload + "\n```\n补充说明"
        self.assertEqual(parse_payload(text).raw_kind, "team_receipt_fenced_json")
        with self.assertRaises(ReceiptError):
            parse_payload(text.replace("task-13", "some-other-task"))

    def test_all_required_fields_and_exact_schema(self):
        data = example_receipt()
        for field in tuple(data):
            with self.subTest(field=field):
                missing = dict(data)
                missing.pop(field)
                with self.assertRaises(ReceiptError):
                    parse_payload(json.dumps(missing))
        with self.assertRaises(ReceiptError):
            parse_payload(json.dumps({**data, "extra": 1}))

    def test_run_identity_and_empty_model_are_exact(self):
        for field in ("task_id", "run_id", "agent", "model"):
            with self.subTest(field=field):
                changed = dict(IDENTITY)
                changed[field] = "wrong"
                with self.assertRaises(ReceiptError):
                    parse_receipt(json.dumps(example_receipt(**{field: "wrong"})), **IDENTITY)
        blank_identity = {**IDENTITY, "model": ""}
        blank = example_receipt(model="")
        self.assertEqual(parse_receipt(json.dumps(blank), **blank_identity).model, "")
        with self.assertRaises(ReceiptError):
            parse_receipt(json.dumps(blank), **IDENTITY)

    def test_rejects_unknown_status_and_schema(self):
        for field, value in (("status", "paused"), ("schema_version", "2.0")):
            with self.subTest(field=field), self.assertRaises(ReceiptError):
                parse_payload(json.dumps(example_receipt(**{field: value})))

    def test_verification_structure_and_consistency(self):
        good = example_receipt()["verification"]
        invalid = [
            dict(good, commands="echo"), dict(good, evidence=[False]),
            dict(good, tests_passed=False), dict(good, tests_failed=-1),
            dict(good, extra=True),
        ]
        for verification in invalid:
            with self.subTest(verification=verification), self.assertRaises(ReceiptError):
                parse_payload(json.dumps(example_receipt(verification=verification)))

    def test_rejects_duplicate_json_keys(self):
        text = '{"schema_version":"1.0","schema_version":"1.0"}'
        with self.assertRaises(ReceiptError):
            parse_payload(text)

    def test_rejects_oversized_receipt(self):
        with self.assertRaises(ReceiptError):
            parse_payload("x" * (MAX_RECEIPT_BYTES + 1))

    def test_legacy_markers_return_claim(self):
        for text, status in (("TEAM_QUESTION: 需要确认范围", "question"), ("TEAM_BLOCKED：等待依赖", "blocked")):
            with self.subTest(text=text):
                receipt = parse_payload(text)
                self.assertEqual(receipt.status, status)
                self.assertEqual(receipt.claim, "需要确认范围" if status == "question" else "等待依赖")
                self.assertEqual(receipt.raw_kind, "legacy_marker")

    def test_natural_language_prefix_returns_claim(self):
        receipt = parse_payload("遇到问题：接口定义尚未确定")
        self.assertEqual(receipt.status, "question")
        self.assertEqual(receipt.claim, "接口定义尚未确定")
        self.assertEqual(receipt.raw_kind, "legacy_natural_prefix")

    def test_plain_legacy_text_is_a_claim(self):
        receipt = parse_payload("普通文本，没有受支持的前缀")
        self.assertEqual((receipt.raw_kind, receipt.status), ("legacy_text", "completed"))
        self.assertIsNone(receipt.verification)


if __name__ == "__main__":
    unittest.main()
